"""Talk to a (possibly remote) Ollama daemon.

Discovery is best-effort: if Ollama is unreachable we return empty/raise so the
rest of the app keeps working with cloud models only. Management calls (pull,
delete) proxy Ollama's native API so the "Add AI" page can install/remove models.
"""

import json
from typing import AsyncIterator

import httpx

from .. import db
from ..config import DEFAULT_OLLAMA_HOST


def ollama_host() -> str:
    """Runtime host: a UI-saved override, else the .env / default."""
    return db.get_setting("ollama_host", DEFAULT_OLLAMA_HOST) or DEFAULT_OLLAMA_HOST


async def list_local_models() -> list[dict]:
    """Return installed Ollama models, or [] if the daemon isn't reachable."""
    host = ollama_host()
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            resp = await client.get(f"{host}/api/tags")
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return []

    models = []
    for m in data.get("models", []):
        name = m.get("name")  # e.g. "llama3.1:8b"
        if not name:
            continue
        models.append(
            {
                # Our stable id. resolve() in registry.py maps it for LiteLLM.
                "id": f"ollama/{name}",
                "label": name,
                "provider": "ollama",
                "type": "local",
                "available": True,
            }
        )
    return models


async def is_reachable() -> bool:
    host = ollama_host()
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            await client.get(f"{host}/api/tags")
        return True
    except Exception:
        return False


async def installed() -> dict[str, dict]:
    """name -> {size_bytes, params, family} for installed models ({} if down)."""
    host = ollama_host()
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            resp = await client.get(f"{host}/api/tags")
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return {}

    out: dict[str, dict] = {}
    for m in data.get("models", []):
        name = m.get("name")
        if not name:
            continue
        details = m.get("details", {}) or {}
        out[name] = {
            "size_bytes": m.get("size", 0),
            "params": details.get("parameter_size"),
            "family": details.get("family"),
        }
    return out


async def pull(name: str) -> AsyncIterator[dict]:
    """Stream Ollama's pull progress as dicts: {status, completed?, total?, digest?}."""
    host = ollama_host()
    async with httpx.AsyncClient(timeout=None) as client:
        async with client.stream(
            "POST", f"{host}/api/pull", json={"model": name, "stream": True}
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if line:
                    yield json.loads(line)


async def delete(name: str) -> None:
    host = ollama_host()
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.request("DELETE", f"{host}/api/delete", json={"model": name})
        resp.raise_for_status()


async def show(name: str) -> dict | None:
    """Local metadata for an installed model (parameter_size, family) or None."""
    host = ollama_host()
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.post(f"{host}/api/show", json={"model": name})
            resp.raise_for_status()
            return resp.json()
    except Exception:
        return None
