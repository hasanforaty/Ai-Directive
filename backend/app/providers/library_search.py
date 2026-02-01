"""Search the live Ollama library via a community API (best-effort).

Ollama has no official endpoint to list/search its model library, so we use a
community service (ollamadb.dev by default). This is purely for *discovery* —
the user adds a result to their list, and accurate metadata is backfilled
locally from Ollama's /api/show once the model is actually installed. So we only
really need the model name here; everything else is a nice-to-have, parsed
defensively because the external schema isn't guaranteed.

Configurable via LIBRARY_SEARCH_URL so it can point at a self-hosted instance
(e.g. frefrik/ollama-models-api) instead of depending on a third party.
"""

import os

import httpx

SEARCH_URL = os.getenv("LIBRARY_SEARCH_URL", "https://ollamadb.dev/api/v1/models")


def _first(d: dict, *keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def _normalize(item: dict) -> dict | None:
    name = _first(item, "model_identifier", "model_name", "name", "identifier")
    if not name:
        return None
    caps = _first(item, "capability", "capabilities", "tags", "labels", "categories")
    if isinstance(caps, str):
        caps = [caps]
    return {
        "name": name,
        "label": _first(item, "model_name", "label", "name") or name,
        "description": _first(item, "description", "summary") or "",
        "tags": caps or [],
        "family": _first(item, "family", "model_type"),
        "pulls": _first(item, "pulls", "downloads", "pull_count"),
    }


async def search(query: str, limit: int = 24) -> dict:
    """Return {ok, results, error}. Never raises — degrades to ok=False."""
    params = {"limit": limit}
    if query:
        params["search"] = query
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.get(SEARCH_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        return {"ok": False, "results": [], "error": str(exc)}

    # The payload may be a bare list or wrapped under a common key.
    items = data if isinstance(data, list) else (
        data.get("models") or data.get("results") or data.get("data") or []
    )
    results = [r for r in (_normalize(it) for it in items if isinstance(it, dict)) if r]
    return {"ok": True, "results": results, "error": None}
