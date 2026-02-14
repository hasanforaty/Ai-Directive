"""Talk to a (possibly remote) Ollama daemon.

Discovery is best-effort: if Ollama is unreachable we return empty/raise so the
rest of the app keeps working with cloud models only. Management calls (pull,
delete) proxy Ollama's native API so the "Add AI" page can install/remove models.
"""

import asyncio
import hashlib
import json
from pathlib import Path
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


def _sha256_file(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


async def _aiter_file(path: Path, chunk: int = 1 << 20) -> AsyncIterator[bytes]:
    f = await asyncio.to_thread(open, path, "rb")
    try:
        while True:
            block = await asyncio.to_thread(f.read, chunk)
            if not block:
                break
            yield block
    finally:
        await asyncio.to_thread(f.close)


async def import_gguf(name: str, paths: list[str]) -> AsyncIterator[dict]:
    """Register one or more local .gguf files as a single model in Ollama.

    The backend pushes each file to Ollama as a blob, then creates the model
    from all of them via /api/create's multi-file `files` map — so this works
    even when Ollama runs elsewhere. Passing a vision model's language GGUF plus
    its mmproj (projector) GGUF imports a working multimodal model. Yields
    progress dicts ({status,...} or {error}).
    """
    host = ollama_host()
    try:
        files: dict[str, str] = {}
        async with httpx.AsyncClient(timeout=None) as client:
            for path in paths:
                p = Path(path).expanduser()
                if not p.is_file():
                    yield {"error": f"File not found on the server at: {path}"}
                    return
                if p.suffix.lower() != ".gguf":
                    yield {"error": f"Not a .gguf file: {p.name}"}
                    return
                yield {"status": f"hashing {p.name}…"}
                digest = await asyncio.to_thread(_sha256_file, str(p))
                head = await client.head(f"{host}/api/blobs/sha256:{digest}")
                if head.status_code != 200:
                    yield {"status": f"uploading {p.name}…"}
                    up = await client.post(
                        f"{host}/api/blobs/sha256:{digest}", content=_aiter_file(p)
                    )
                    up.raise_for_status()
                files[p.name] = f"sha256:{digest}"
            async with client.stream(
                "POST", f"{host}/api/create",
                json={"model": name, "files": files},
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if line:
                        yield json.loads(line)
    except Exception as exc:
        yield {"error": str(exc)}
