"""Discover models from a (possibly remote) Ollama daemon.

Ollama exposes GET /api/tags listing installed models. We never assume it's
running — if it's unreachable we just return an empty list so the rest of the
app keeps working with cloud models only.
"""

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
