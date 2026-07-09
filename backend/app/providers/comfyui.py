"""Talk to a local ComfyUI sidecar — the runtime for Qwen3-TTS voice synthesis.

ComfyUI (github.com/Comfy-Org/ComfyUI) runs as a separate GPU process (default
:8188) exposing a small, stable HTTP contract we automate exactly like
``ollama.py`` automates the Ollama daemon:

    POST /prompt              queue an api-format graph  -> {"prompt_id": ...}
    GET  /history/{id}        completion status + produced-file refs
    GET  /view?filename=..    stream an output file's bytes
    GET  /object_info[/X]     installed nodes + their input schema

Health/discovery is best-effort and never raises into status paths — a missing
sidecar just means voice is unavailable, not a broken app. The base URL is
operator-configured (a local service), so we validate its scheme but do not run
the model-facing SSRF guard used for user/model-supplied URLs in ``web.py``.
"""

import json
from urllib.parse import quote, urlencode

import httpx

from .. import config, db


class ComfyUIError(RuntimeError):
    """A ComfyUI call failed in a way the caller should surface to the user."""


def comfyui_base() -> str:
    """Runtime base URL: a UI-saved override, else the .env / default."""
    base = db.get_setting("comfyui_base", config.COMFYUI_BASE) or config.COMFYUI_BASE
    base = base.rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = f"http://{base}"
    return base


async def is_reachable() -> bool:
    """True if the sidecar answers. Cheap, short timeout, never raises."""
    base = comfyui_base()
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base}/system_stats")
            return resp.status_code == 200
    except Exception:
        return False


async def object_info(class_type: str | None = None) -> dict:
    """Installed nodes and their input schema ({} if unreachable/absent)."""
    base = comfyui_base()
    path = f"/object_info/{quote(class_type)}" if class_type else "/object_info"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{base}{path}")
            resp.raise_for_status()
            return resp.json()
    except Exception:
        return {}


async def has_node(class_type: str) -> bool:
    """Is a given node class installed in the sidecar?"""
    return class_type in (await object_info(class_type))


def combo_options(info: dict, class_type: str, field: str) -> list[str]:
    """Extract a combo input's allowed values from an /object_info payload.

    ComfyUI encodes a dropdown input as ``[[opt, opt, ...], {..meta..}]`` under
    the node's ``input.required``/``input.optional``. Defensive: returns [] on
    any shape we don't recognise so callers fall back to configured defaults.
    """
    try:
        spec = info[class_type]["input"]
    except (KeyError, TypeError):
        return []
    for section in ("required", "optional"):
        entry = (spec.get(section) or {}).get(field) if isinstance(spec, dict) else None
        if isinstance(entry, list) and entry and isinstance(entry[0], list):
            return [str(o) for o in entry[0]]
    return []


def input_fields(info: dict, class_type: str) -> set[str]:
    """The set of input names a node accepts, from an /object_info payload.

    Used to feature-detect optional inputs (e.g. `seed`) so we only send what a
    given node build actually understands — some ComfyUI-Qwen-TTS versions
    expose a seed, others don't.
    """
    try:
        spec = info[class_type]["input"]
    except (KeyError, TypeError):
        return set()
    fields: set[str] = set()
    for section in ("required", "optional"):
        if isinstance(spec, dict) and isinstance(spec.get(section), dict):
            fields.update(spec[section])
    return fields


async def queue_prompt(graph: dict, client_id: str) -> str:
    """Queue an api-format workflow graph; return its prompt_id.

    Raises ComfyUIError on a validation/queue rejection with the node error
    detail, which is the actionable part (bad input, missing node, wrong type).
    """
    base = comfyui_base()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{base}/prompt", json={"prompt": graph, "client_id": client_id}
        )
        if resp.status_code >= 400:
            raise ComfyUIError(_prompt_error(resp))
        data = resp.json()
    prompt_id = data.get("prompt_id")
    if not prompt_id:
        raise ComfyUIError("ComfyUI accepted the request but returned no prompt id")
    return prompt_id


def _prompt_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except Exception:
        return f"ComfyUI rejected the workflow (HTTP {resp.status_code})"
    err = body.get("error") or {}
    msg = err.get("message") or body.get("message") or "invalid workflow"
    node_errors = body.get("node_errors")
    if node_errors:
        msg = f"{msg}: {json.dumps(node_errors)[:400]}"
    return f"ComfyUI rejected the workflow: {msg}"


async def get_history(prompt_id: str) -> dict:
    """The history record for one prompt ({} until it has been queued/run)."""
    base = comfyui_base()
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{base}/history/{prompt_id}")
        resp.raise_for_status()
        return resp.json()


def audio_outputs(history_entry: dict) -> list[dict]:
    """Pull audio file refs {filename, subfolder, type} from a history entry."""
    refs: list[dict] = []
    for node_out in (history_entry.get("outputs") or {}).values():
        if not isinstance(node_out, dict):
            continue
        for ref in node_out.get("audio") or []:
            if isinstance(ref, dict) and ref.get("filename"):
                refs.append(ref)
    return refs


async def fetch_output(ref: dict) -> bytes:
    """Download one produced file's bytes via /view."""
    base = comfyui_base()
    params = urlencode({
        "filename": ref.get("filename", ""),
        "subfolder": ref.get("subfolder", ""),
        "type": ref.get("type", "output"),
    })
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(f"{base}/view?{params}")
        resp.raise_for_status()
        return resp.content


async def upload_audio(filename: str, data: bytes) -> str:
    """Upload a reference clip into ComfyUI's input dir; return the name a
    ``LoadAudio`` node can reference. ComfyUI's ``/upload/image`` endpoint stores
    any file type into ``input/`` (the field is called ``image`` for legacy
    reasons). Raises ComfyUIError so the caller can surface a clean message.
    """
    base = comfyui_base()
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{base}/upload/image",
                files={"image": (filename, data, "application/octet-stream")},
                data={"type": "input", "overwrite": "true"},
            )
            resp.raise_for_status()
            body = resp.json()
    except Exception as exc:
        raise ComfyUIError(f"ComfyUI reference-audio upload failed: {exc}") from exc
    name = body.get("name") or filename
    subfolder = body.get("subfolder") or ""
    return f"{subfolder}/{name}" if subfolder else name
