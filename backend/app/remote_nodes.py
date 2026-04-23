"""Trusted AI Directive remote-node client helpers."""

import json
import time
from dataclasses import dataclass
from typing import AsyncIterator

import httpx

from . import db, secret_store

REMOTE_PREFIX = "remote/"
DEFAULT_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_REQUEST_BYTES = 1_048_576
MIN_TIMEOUT_SECONDS = 1.0
MAX_TIMEOUT_SECONDS = 600.0
MIN_MAX_REQUEST_BYTES = 16_384
MAX_MAX_REQUEST_BYTES = 10_485_760


@dataclass
class RemoteModelRef:
    node_slug: str
    model_id: str


class RemoteNodeError(RuntimeError):
    pass


def is_remote_model_id(model_id: str) -> bool:
    return model_id.startswith(REMOTE_PREFIX)


def split_remote_model_id(model_id: str) -> RemoteModelRef:
    try:
        _, slug, local_model_id = model_id.split("/", 2)
    except ValueError as exc:
        raise RemoteNodeError("remote model id must be remote/<node>/<model>") from exc
    if not slug or not local_model_id:
        raise RemoteNodeError("remote model id must be remote/<node>/<model>")
    return RemoteModelRef(node_slug=slug, model_id=local_model_id)


def _node_url(row: dict, path: str) -> str:
    return f"{row['base_url'].rstrip('/')}{path}"


def _decrypt_token(row: dict) -> str:
    try:
        return secret_store.decrypt_secret(row["token_ciphertext"])
    except secret_store.SecretKeyMissing as exc:
        raise RemoteNodeError(f"{secret_store.SECRETS_KEY_ENV} is required for remote node tokens") from exc
    except secret_store.SecretDecryptError as exc:
        raise RemoteNodeError("remote node token could not be decrypted") from exc


def timeout_for_node(node: dict) -> httpx.Timeout:
    try:
        seconds = float(node.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError):
        seconds = DEFAULT_TIMEOUT_SECONDS
    seconds = min(MAX_TIMEOUT_SECONDS, max(MIN_TIMEOUT_SECONDS, seconds))
    return httpx.Timeout(seconds, connect=min(10.0, seconds), read=seconds)


def max_request_bytes_for_node(node: dict) -> int:
    try:
        value = int(node.get("max_request_bytes") or DEFAULT_MAX_REQUEST_BYTES)
    except (TypeError, ValueError):
        value = DEFAULT_MAX_REQUEST_BYTES
    return min(MAX_MAX_REQUEST_BYTES, max(MIN_MAX_REQUEST_BYTES, value))


def _remote_model_row(node: dict, model: dict) -> dict:
    model_id = str(model.get("id") or "")
    return {
        **model,
        "id": f"remote/{node['slug']}/{model_id}",
        "label": model.get("label") or model_id,
        "provider": f"remote:{node['slug']}",
        "type": "cloud",
        "available": bool(model.get("available", True)),
        "chat": bool(model.get("chat", True)),
        "remote": True,
        "node_slug": node["slug"],
        "node_name": node["name"],
        "node_model_id": model_id,
        "route_tags": ["remote-node", "private"],
    }


async def _fetch_node_models(node: dict, token: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=timeout_for_node(node)) as client:
        resp = await client.get(_node_url(node, "/api/node/models"), headers={"Authorization": f"Bearer {token}"})
        resp.raise_for_status()
        body = resp.json()
    return [m for m in body.get("models", []) if m.get("id")]


async def _fetch_node_health(node: dict, token: str) -> dict:
    async with httpx.AsyncClient(timeout=timeout_for_node(node)) as client:
        resp = await client.get(_node_url(node, "/api/node/health"), headers={"Authorization": f"Bearer {token}"})
        resp.raise_for_status()
        return resp.json()


async def check_node(node: dict) -> dict:
    """Validate node auth/reachability and return safe check metadata."""
    token = _decrypt_token(node)
    started = time.perf_counter()
    health = await _fetch_node_health(node, token)
    models = await _fetch_node_models(node, token)
    return {
        "ok": True,
        "health": health,
        "model_count": len(models),
        "latency_ms": max(0, round((time.perf_counter() - started) * 1000)),
    }


async def list_models() -> list[dict]:
    """Discover enabled remote-node models, skipping locked/offline nodes."""
    out: list[dict] = []
    for node in db.list_remote_nodes():
        if not node.get("enabled"):
            continue
        try:
            token = _decrypt_token(node)
            models = await _fetch_node_models(node, token)
        except Exception:
            continue
        out.extend(_remote_model_row(node, m) for m in models if m.get("chat", True) is not False)
    return out


async def stream_completion(model_id: str, messages: list[dict]) -> AsyncIterator[dict]:
    ref = split_remote_model_id(model_id)
    node = db.get_remote_node_by_slug(ref.node_slug)
    if node is None or not node.get("enabled"):
        raise RemoteNodeError(f"remote node '{ref.node_slug}' is not configured or is disabled")
    token = _decrypt_token(node)
    payload = {"messages": messages, "model_id": ref.model_id}
    size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    limit = max_request_bytes_for_node(node)
    if size > limit:
        raise RemoteNodeError(f"remote node request is {size} bytes, above this node's {limit} byte limit")

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_for_node(node)) as client:
            async with client.stream(
                "POST",
                _node_url(node, "/api/node/complete"),
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line.removeprefix("data:").strip()
                    if not raw:
                        continue
                    try:
                        yield json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise RemoteNodeError("remote node returned invalid SSE JSON") from exc
        db.add_remote_node_event(
            node_id=node.get("id"),
            node_slug=node.get("slug"),
            event="completion",
            status="ok",
            latency_ms=max(0, round((time.perf_counter() - started) * 1000)),
        )
    except Exception as exc:
        db.add_remote_node_event(
            node_id=node.get("id"),
            node_slug=node.get("slug"),
            event="completion",
            status="error",
            error=str(exc),
            latency_ms=max(0, round((time.perf_counter() - started) * 1000)),
        )
        raise


async def complete_text(model_id: str, messages: list[dict]) -> str:
    parts: list[str] = []
    async for event in stream_completion(model_id, messages):
        if event.get("type") == "token":
            parts.append(str(event.get("text") or ""))
        elif event.get("type") == "error":
            raise RemoteNodeError(str(event.get("text") or "remote node completion failed"))
    return "".join(parts)
