"""HTTP layer for the aidir CLI — the single place that talks to the backend.

The REPL, the one-shot commands, and the tests all go through here. Functions
raise `BackendError` (never call sys.exit) so the interactive REPL can show a
message and keep running; the one-shot Typer commands catch it and exit.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterator
from urllib.parse import urlencode

import httpx

API = os.getenv("AIDIR_API", "http://localhost:8000").rstrip("/")


class BackendError(Exception):
    """The backend is unreachable or returned an error — recoverable in the REPL."""


def get_json(path: str) -> dict:
    try:
        r = httpx.get(f"{API}{path}", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        raise BackendError(f"cannot reach backend at {API} ({exc})") from exc


def get_models() -> list[dict]:
    return get_json("/api/models")["models"]


def available_models() -> list[dict]:
    return [m for m in get_models() if m.get("available")]


def resolve_model(name: str | None, models: list[dict] | None = None) -> str:
    """Pick a model id: exact/suffix/label match for `name`, else first local.

    Pure when `models` is supplied (used by tests); otherwise fetches them.
    """
    models = models if models is not None else available_models()
    if not models:
        raise BackendError("no usable models — start Ollama or add an API key")
    if name:
        for m in models:
            if name in (m["id"], m["label"]) or m["id"].endswith(name):
                return m["id"]
        raise BackendError(f"model '{name}' not found / not available")
    local = [m for m in models if m["type"] == "local"]
    return (local or models)[0]["id"]


def stream_events(
    messages: list[dict],
    model_id: str,
    pattern_id: str = "single_chat",
    members: list[str] | None = None,
    judge: str | None = None,
    participants: list[str] | None = None,
    use_memory: bool = False,
    memory_tags: list[str] | None = None,
    memory_scope: str = "app",
    memory_project_path: str | None = None,
    compact_now: bool = False,
    compact_model: str | None = None,
    allow_paid_compaction: bool = False,
) -> Iterator[dict]:
    """Yield parsed SSE event dicts from `POST /api/complete`.

    Fast connect timeout so a dead backend fails quickly; no read timeout so long
    generations stream freely. The caller may raise `KeyboardInterrupt` to cancel
    mid-stream — the `with` block closes the connection cleanly.
    """
    body: dict = {"messages": messages, "model_id": model_id, "pattern_id": pattern_id}
    if members:
        body["members"] = members
    if judge:
        body["judge"] = judge
    if participants:
        body["participants"] = participants
    if use_memory:
        body["use_memory"] = True
        body["memory_scope"] = memory_scope
        if memory_project_path:
            body["memory_project_path"] = memory_project_path
        if memory_tags:
            body["memory_tags"] = memory_tags
    if compact_now:
        body["compact_now"] = True
    if compact_model:
        body["compact_model"] = compact_model
    if allow_paid_compaction:
        body["allow_paid_compaction"] = True
    try:
        with httpx.stream(
            "POST", f"{API}/api/complete", json=body,
            timeout=httpx.Timeout(10.0, read=None),
        ) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if line.startswith("data: "):
                    yield json.loads(line[6:])
    except httpx.HTTPError as exc:
        raise BackendError(f"request failed: {exc}") from exc


def context_preflight(
    messages: list[dict],
    model_id: str,
    *,
    compact_now: bool = False,
    compact_model: str | None = None,
    allow_paid_compaction: bool = False,
) -> dict:
    body = {
        "messages": messages,
        "model_id": model_id,
        "compact_now": compact_now,
        "compact_model": compact_model,
        "allow_paid_compaction": allow_paid_compaction,
    }
    return _post("/api/context/preflight", body)["report"]


def context_compact(
    messages: list[dict],
    model_id: str,
    *,
    compact_model: str | None = None,
    allow_paid_compaction: bool = False,
) -> dict:
    body = {
        "messages": messages,
        "model_id": model_id,
        "compact_now": True,
        "compact_model": compact_model,
        "allow_paid_compaction": allow_paid_compaction,
    }
    return _post("/api/context/compact", body)


# --- agent (poll-based: run, poll, approve, cancel) --------------------------

def _post(path: str, body: dict | None = None) -> dict:
    try:
        r = httpx.post(f"{API}{path}", json=body or {}, timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        raise BackendError(f"request failed: {exc}") from exc


def _put(path: str, body: dict | None = None) -> dict:
    try:
        r = httpx.put(f"{API}{path}", json=body or {}, timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        raise BackendError(f"request failed: {exc}") from exc


def _delete(path: str) -> dict:
    try:
        r = httpx.delete(f"{API}{path}", timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        raise BackendError(f"request failed: {exc}") from exc


def list_gateway_connections() -> list[dict]:
    return get_json("/api/gateway/connections")["connections"]


def create_gateway_connection(
    *,
    name: str,
    api_style: str,
    model_alias: str,
    route_type: str,
    route_config: dict,
    limits: dict | None = None,
    enabled: bool = True,
) -> dict:
    return _post("/api/gateway/connections", {
        "name": name,
        "api_style": api_style,
        "model_alias": model_alias,
        "route_type": route_type,
        "route_config": route_config,
        "limits": limits or {},
        "enabled": enabled,
    })


def update_gateway_connection(connection_id: int, **updates) -> dict:
    return _put(f"/api/gateway/connections/{connection_id}", updates)["connection"]


def rotate_gateway_connection_token(connection_id: int) -> dict:
    return _post(f"/api/gateway/connections/{connection_id}/rotate-token")


def delete_gateway_connection(connection_id: int) -> bool:
    return bool(_delete(f"/api/gateway/connections/{connection_id}").get("ok"))


def list_gateway_events(connection_id: int | None = None, limit: int = 20) -> list[dict]:
    params = {"limit": limit}
    if connection_id is not None:
        params["connection_id"] = connection_id
    return get_json(f"/api/gateway/events?{urlencode(params)}")["events"]


def test_gateway_connection(connection_id: int, prompt: str) -> dict:
    return _post(f"/api/gateway/connections/{connection_id}/test", {"prompt": prompt})


def start_agent(body: dict) -> dict:
    """POST /api/agent/run — returns the new session row (with `id`, `status`)."""
    return _post("/api/agent/run", body)


def get_agent(sid: int) -> dict:
    """GET /api/agent/{sid} — the session row with the growing `steps[]`."""
    return get_json(f"/api/agent/{sid}")


def approve_agent(sid: int, approved: bool) -> None:
    _post(f"/api/agent/{sid}/approve", {"approved": approved})


def cancel_agent(sid: int) -> None:
    _post(f"/api/agent/{sid}/cancel")


def list_tools() -> list[dict]:
    """GET /api/tools — builtin + MCP tools, for the agent tool picker."""
    return get_json("/api/tools")["tools"]


def _memory_query(scope: str = "app", project_path: str | None = None) -> str:
    params = {"scope": scope}
    if project_path:
        params["project_path"] = project_path
    return "?" + urlencode(params)


def list_memory_notes(scope: str = "app", project_path: str | None = None) -> list[dict]:
    return get_json(f"/api/memory/notes{_memory_query(scope, project_path)}")["notes"]


def search_memory(query: str, tags: list[str] | None = None,
                  scope: str = "app", project_path: str | None = None) -> list[dict]:
    return _post("/api/memory/search", {
        "query": query,
        "tags": tags or [],
        "scope": scope,
        "project_path": project_path,
    })["results"]


def add_memory_note(title: str, body: str, tags: list[str] | None = None,
                    scope: str = "app", project_path: str | None = None) -> dict:
    return _post("/api/memory/notes", {
        "title": title,
        "body": body,
        "tags": tags or [],
        "scope": scope,
        "project_path": project_path,
    })["note"]


def delete_memory_note(note_id: str) -> bool:
    try:
        r = httpx.delete(f"{API}/api/memory/notes/{note_id}", timeout=10)
        r.raise_for_status()
        return bool(r.json().get("ok"))
    except Exception as exc:
        raise BackendError(f"request failed: {exc}") from exc


def list_memory_proposals() -> list[dict]:
    return get_json("/api/memory/proposals")["proposals"]


def apply_memory_proposal(proposal_id: int) -> dict:
    return _post(f"/api/memory/proposals/{proposal_id}/apply")


def reject_memory_proposal(proposal_id: int) -> dict:
    return _post(f"/api/memory/proposals/{proposal_id}/reject")["proposal"]


# --- workflows (poll-based: run, poll, cancel) --------------------------------

def list_workflows() -> list[dict]:
    """GET /api/workflows — id/name/schedule only; no steps (list endpoint)."""
    return get_json("/api/workflows")["workflows"]


def get_workflow(wid: int) -> dict:
    """GET /api/workflows/{wid} — includes `steps`."""
    return get_json(f"/api/workflows/{wid}")


def run_workflow(wid: int, allow_mutating_tools: bool = False,
                 allow_host_generated_code: bool = False) -> dict:
    """POST /api/workflows/{wid}/run — starts a background run, returns its row."""
    return _post(f"/api/workflows/{wid}/run", {
        "allow_mutating_tools": allow_mutating_tools,
        "allow_host_generated_code": allow_host_generated_code,
    })


def get_run(run_id: int) -> dict:
    """GET /api/runs/{run_id} — the run row with the growing `log[]`."""
    return get_json(f"/api/runs/{run_id}")


def cancel_run(run_id: int) -> None:
    _post(f"/api/runs/{run_id}/cancel")


# --- RAG / Knowledge -----------------------------------------------------------

def list_rag_documents() -> dict:
    """GET /api/rag/documents — {"documents": [...], "stale_documents": int}."""
    return get_json("/api/rag/documents")


def rag_ingest_text(text: str, title: str | None = None,
                    tags: list[str] | None = None) -> dict:
    return _post("/api/rag/documents", {
        "text": text,
        "title": title,
        "tags": tags or [],
    })


def rag_ingest_url(url: str, title: str | None = None,
                   tags: list[str] | None = None) -> dict:
    return _post("/api/rag/documents", {
        "url": url,
        "title": title,
        "tags": tags or [],
    })


def rag_ingest_file(path: str, title: str | None = None,
                    tags: list[str] | None = None) -> dict:
    """POST /api/rag/files — multipart upload; tags go as a comma-joined form field."""
    p = Path(path)
    data: dict = {}
    if title:
        data["title"] = title
    if tags:
        data["tags"] = ",".join(tags)
    try:
        with open(p, "rb") as fh:
            r = httpx.post(f"{API}/api/rag/files", data=data,
                           files={"file": (p.name, fh)}, timeout=60)
            r.raise_for_status()
            return r.json()
    except Exception as exc:
        raise BackendError(f"request failed: {exc}") from exc


def rag_search(query: str, k: int | None = None,
               tags: list[str] | None = None) -> list[dict]:
    body: dict = {"query": query, "tags": tags or []}
    if k is not None:
        body["k"] = k
    return _post("/api/rag/search", body)["results"]
