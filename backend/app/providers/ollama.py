"""Talk to a (possibly remote) Ollama daemon.

Discovery is best-effort: if Ollama is unreachable we return empty/raise so the
rest of the app keeps working with cloud models only. Management calls (pull,
delete) proxy Ollama's native API so the "Add AI" page can install/remove models.
"""

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import AsyncIterator
from urllib.parse import urljoin

import httpx

from .. import config, db, web
from ..config import DEFAULT_OLLAMA_HOST

# Encoder families that produce embeddings, not chat completions. Selecting one
# for chat fails with Ollama's "does not support chat" — so we flag them
# `chat: False` and the chat UIs / planner filter them out (RAG still uses them
# via config.RAG_EMBED_MODEL, not the registry).
_EMBEDDING_FAMILIES = {"bert", "nomic-bert"}


_VISION_NAME_HINTS = ("vl", "vision", "llava", "moondream", "minicpm-v", "bakllava")


def _is_vision_model(name: str, details: dict) -> bool:
    """Name/family heuristic — Ollama's /api/tags doesn't expose modality."""
    base = name.lower()
    families = " ".join(details.get("families") or []).lower()
    return any(h in base or h in families for h in _VISION_NAME_HINTS)


def _is_embedding_model(name: str, details: dict) -> bool:
    """Heuristic: is this an embedding-only model (no chat completion)?

    Trust three cheap signals from `/api/tags`: a known encoder family, an
    "embed" in the name, or an exact match on the configured RAG embed model
    (covers a custom embed model whose name/family give nothing away).
    """
    fams = {(details.get("family") or "").lower(), *(
        (f or "").lower() for f in (details.get("families") or [])
    )}
    if fams & _EMBEDDING_FAMILIES:
        return True
    base = name.split(":")[0].lower()
    if "embed" in base:
        return True
    return base == config.RAG_EMBED_MODEL.split(":")[0].lower()


def ollama_host() -> str:
    """Runtime host: a UI-saved override, else the .env / default."""
    return db.get_setting("ollama_host", DEFAULT_OLLAMA_HOST) or DEFAULT_OLLAMA_HOST


async def list_cloud_models(api_key: str) -> list[dict]:
    """List Ollama **Cloud** models available to this API key (OpenAI-compatible
    `/v1/models`). Returns [] if no key or the call fails — never raises, so it
    can't break the model list. ids are prefixed `ollamacloud/` so `resolve`
    routes them to ollama.com (not the local daemon); they're typed `cloud` so
    the UI shows them apart from on-device models."""
    if not api_key:
        return []
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{config.OLLAMA_CLOUD_BASE}/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return []
    out = []
    for m in data.get("data", []):
        name = m.get("id")
        if name:
            out.append({
                "id": f"ollamacloud/{name}", "label": name,
                "provider": "ollama", "type": "cloud", "available": True, "chat": True,
                "route_tags": ["cloud", "direct", "hosted"],
            })
    return out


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
        details = m.get("details", {}) or {}
        models.append(
            {
                # Our stable id. resolve() in registry.py maps it for LiteLLM.
                "id": f"ollama/{name}",
                "label": name,
                "provider": "ollama",
                "type": "local",
                "available": True,
                # False for embedding-only models so chat selectors skip them.
                "chat": not _is_embedding_model(name, details),
                "vision": _is_vision_model(name, details),
                "route_tags": ["local", "private", "no-api-key"],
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


async def loaded() -> list[dict]:
    """Models currently resident in memory (Ollama /api/ps), [] if unreachable.

    Per model: name, size_gb (bytes resident), size_vram_gb (bytes on GPU), a
    computed `placement` ('gpu'|'cpu'|'partial'), and `expires_at` (when Ollama
    will auto-unload it). Warming removes load time, not weight — a model bigger
    than memory still offloads/swaps and stays slow.
    """
    host = ollama_host()
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            resp = await client.get(f"{host}/api/ps")
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return []

    out: list[dict] = []
    for m in data.get("models", []):
        name = m.get("name")
        if not name:
            continue
        size = m.get("size", 0) or 0
        vram = m.get("size_vram", 0) or 0
        placement = "gpu" if vram and vram >= size else "cpu" if vram == 0 else "partial"
        out.append({
            "name": name,
            "size_gb": round(size / 1_000_000_000, 1),
            "size_vram_gb": round(vram / 1_000_000_000, 1),
            "placement": placement,
            "expires_at": m.get("expires_at"),
        })
    return out


def _normalize_keep_alive(keep_alive: str | int) -> str | int:
    if isinstance(keep_alive, str) and keep_alive.strip() == "-1":
        return -1
    return keep_alive


async def load(name: str, keep_alive: str | int = -1) -> None:
    """Warm a model into memory without generating (empty prompt).

    keep_alive: numeric -1 holds it resident until explicitly unloaded; a
    duration like "30m" keeps it for that long. Legacy UI/API callers may pass
    "-1" as a string; normalize it before calling Ollama because string "-1" can
    behave like an immediate unload on some Ollama builds. Routed through
    ollama_host so it works against a remote daemon too.
    """
    host = ollama_host()
    async with httpx.AsyncClient(timeout=None) as client:
        resp = await client.post(
            f"{host}/api/generate",
            json={"model": name, "prompt": "", "keep_alive": _normalize_keep_alive(keep_alive), "stream": False},
        )
        resp.raise_for_status()


async def unload(name: str) -> None:
    """Evict a model from memory now (keep_alive: 0)."""
    host = ollama_host()
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{host}/api/generate",
            json={"model": name, "keep_alive": 0, "stream": False},
        )
        resp.raise_for_status()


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


def _filename_from_url(url: str) -> str:
    """Best-effort filename for a download URL (last path segment, no query)."""
    name = url.split("?")[0].split("#")[0].rstrip("/").split("/")[-1]
    return name or "download.gguf"


def _gb(n: int) -> str:
    return f"{n / 1_000_000_000:.1f}GB"


def _safe_dirname(name: str) -> str:
    """A filesystem-safe folder name for a model (e.g. 'qwen2.5-coder:7b' ->
    'qwen2.5-coder-7b'). Keeps one folder per model so its file(s) live together."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return safe or "model"


def _download_timeout() -> httpx.Timeout:
    return httpx.Timeout(config.MODEL_DOWNLOAD_TIMEOUT)


def _download_too_large_message(fname: str, size: int) -> str:
    return (
        f"Download for {fname} is larger than the configured limit "
        f"({_gb(size)} > {_gb(config.MODEL_DOWNLOAD_MAX_BYTES)})."
    )


async def download_models(name: str, urls: list[str], dest_dir: Path) -> AsyncIterator[dict]:
    """Download one or more GGUFs from URLs, then import them as a single model.

    Files are streamed into a per-model subfolder (`dest_dir/<model>/`), so a
    model's language GGUF and its mmproj projector live together in one folder.
    Each file resumes/skips if already fully present, with byte progress yielded
    as {status, completed, total}. Once all files are on disk we hand off to
    import_gguf. Yields progress dicts ({status,...} or {error}).
    """
    dest_dir = dest_dir / _safe_dirname(name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=_download_timeout(), follow_redirects=False) as client:
            for url in urls:
                fname = _filename_from_url(url)
                if not fname.lower().endswith(".gguf"):
                    yield {"error": f"URL doesn't point to a .gguf file: {fname}"}
                    return
                dest = dest_dir / fname
                current_url = url
                for _ in range(6):
                    web._assert_public(current_url)
                    async with client.stream("GET", current_url) as resp:
                        if resp.is_redirect:
                            location = resp.headers.get("location")
                            if not location:
                                yield {"error": f"Download redirect for {fname} had no Location header."}
                                return
                            current_url = urljoin(str(resp.url), location)
                            continue
                        if resp.status_code != 200:
                            yield {"error": f"Download failed for {fname} (HTTP {resp.status_code}). "
                                            f"Check the URL — gated/private repos need auth."}
                            return
                        total = int(resp.headers.get("Content-Length") or 0)
                        if total > config.MODEL_DOWNLOAD_MAX_BYTES:
                            yield {"error": _download_too_large_message(fname, total)}
                            return
                        # Skip a file already fully downloaded (same size on disk).
                        if dest.is_file() and total and dest.stat().st_size == total:
                            yield {"status": f"{fname} already downloaded — skipping", "completed": total, "total": total}
                            paths.append(str(dest))
                            break
                        f = await asyncio.to_thread(open, dest, "wb")
                        completed, last_pct = 0, -1
                        try:
                            async for chunk in resp.aiter_bytes(1 << 20):
                                completed += len(chunk)
                                if completed > config.MODEL_DOWNLOAD_MAX_BYTES:
                                    yield {"error": _download_too_large_message(fname, completed)}
                                    return
                                await asyncio.to_thread(f.write, chunk)
                                pct = int(completed * 100 / total) if total else -1
                                if pct != last_pct:  # throttle: only emit on a % change
                                    last_pct = pct
                                    bar = f"{pct}% ({_gb(completed)}/{_gb(total)})" if total else _gb(completed)
                                    yield {"status": f"downloading {fname}… {bar}",
                                           "completed": completed, "total": total}
                        finally:
                            await asyncio.to_thread(f.close)
                        paths.append(str(dest))
                        break
                else:
                    yield {"error": f"Too many redirects while downloading {fname}."}
                    return
        # All files local — register them with Ollama via the existing importer.
        async for ev in import_gguf(name, paths):
            yield ev
    except web.WebError as exc:
        yield {"error": str(exc)}
    except httpx.TimeoutException:
        yield {"error": f"Download timed out after {config.MODEL_DOWNLOAD_TIMEOUT:g}s."}
    except Exception as exc:
        yield {"error": str(exc)}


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
