"""Voice model management — download/remove the Qwen3-TTS models the ComfyUI
sidecar loads, from inside the app (so nobody has to fight the CLI + HF tokens).

This works only when the backend can reach ComfyUI's `models` directory on the
LOCAL filesystem (`config.COMFYUI_MODELS_DIR`, else `~/ComfyUI/models`). When
ComfyUI runs on another machine, management is unavailable — the models are
managed there (the node still auto-downloads on first synth regardless).

Downloads use `huggingface_hub.snapshot_download` into
`<models>/qwen-tts/<repo-name>` (the layout the ComfyUI-Qwen-TTS node expects,
matching its own `download_models.py`). Auth is ambient: `HF_TOKEN` or a stored
`hf auth login` token is picked up automatically — authenticated pulls avoid the
unauthenticated rate-limit stalls. Downloads run as background jobs the UI polls.

Covered by docs/backend/tts.md — update it in the same change as any edit here.
"""

import asyncio
import shutil
import uuid
from pathlib import Path

from . import config

# The Qwen3-TTS family the ComfyUI-Qwen-TTS node loads (its `nodes.py`
# HF_MODEL_MAP + tokenizer). `feature` is what each powers; `size_gb` is a rough
# on-disk estimate for the UI. Dir name = repo id's last path segment.
CATALOG: list[dict] = [
    {"repo": "Qwen/Qwen3-TTS-Tokenizer-12Hz", "label": "Tokenizer (12 Hz)", "size_gb": 0.7, "required": True, "feature": "shared — required by all"},
    {"repo": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", "label": "CustomVoice 0.6B", "size_gb": 2.3, "feature": "read-aloud (fast)"},
    {"repo": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice", "label": "CustomVoice 1.7B", "size_gb": 4.0, "feature": "read-aloud (quality)"},
    {"repo": "Qwen/Qwen3-TTS-12Hz-0.6B-Base", "label": "Base 0.6B", "size_gb": 2.3, "feature": "voice cloning (fast)"},
    {"repo": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "label": "Base 1.7B", "size_gb": 4.0, "feature": "voice cloning (quality)"},
    {"repo": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", "label": "VoiceDesign 1.7B", "size_gb": 4.0, "feature": "voice design"},
]
_BY_REPO = {m["repo"]: m for m in CATALOG}
_VALID_DIRS = {m["repo"].split("/")[-1] for m in CATALOG}

# Bounded in-memory download-job registry (like the TTS job registry).
_JOBS: dict[str, dict] = {}
_JOB_LIMIT = 32


class VoiceModelError(RuntimeError):
    """A model-management failure to surface to the user."""


def models_root() -> Path | None:
    """The `qwen-tts` models dir if it's locally manageable, else None.

    Uses `COMFYUI_MODELS_DIR` when set; otherwise the common `~/ComfyUI/models`.
    Returns None when that base doesn't exist (ComfyUI is remote / not installed).
    """
    base = Path(config.COMFYUI_MODELS_DIR).expanduser() if config.COMFYUI_MODELS_DIR \
        else Path.home() / "ComfyUI" / "models"
    return (base / "qwen-tts") if base.is_dir() else None


def available() -> bool:
    return models_root() is not None


def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _installed(root: Path, repo: str) -> tuple[bool, int]:
    """(installed, size_bytes) for a repo. Installed = dir exists with real files
    and no in-progress .incomplete markers."""
    d = root / repo.split("/")[-1]
    if not d.is_dir():
        return False, 0
    incomplete = any(d.rglob("*.incomplete"))
    size = _dir_size(d)
    return (size > 0 and not incomplete), size


def list_models() -> dict:
    """Catalog + install status. `available` is False when not locally manageable."""
    root = models_root()
    if root is None:
        return {"available": False, "root": None,
                "models": [{**m, "installed": False, "size_bytes": 0, "downloading": False} for m in CATALOG]}
    downloading = {j["repo"] for j in _JOBS.values() if j["status"] in {"pending", "running"}}
    models = []
    for m in CATALOG:
        installed, size = _installed(root, m["repo"])
        models.append({**m, "installed": installed, "size_bytes": size, "downloading": m["repo"] in downloading})
    return {"available": True, "root": str(root), "models": models}


# --- download jobs ----------------------------------------------------------

def start_download(repo: str) -> dict:
    """Kick off a background snapshot download; return the (pending) public job."""
    if repo not in _BY_REPO:
        raise VoiceModelError(f"unknown voice model '{repo}'")
    root = models_root()
    if root is None:
        raise VoiceModelError(
            "voice model management is unavailable — set AIDIR_COMFYUI_MODELS_DIR to a "
            "local ComfyUI models folder (or manage models on the machine running ComfyUI)"
        )
    # Reuse an in-flight job for the same repo rather than starting a second.
    for job in _JOBS.values():
        if job["repo"] == repo and job["status"] in {"pending", "running"}:
            return public_job(job)
    jid = uuid.uuid4().hex
    job = {"id": jid, "repo": repo, "status": "pending", "error": None}
    _JOBS[jid] = job
    _prune_jobs()
    job["task"] = asyncio.create_task(_run_download(jid, repo, root))
    return public_job(job)


async def _run_download(jid: str, repo: str, root: Path) -> None:
    job = _JOBS.get(jid)
    if job is None:
        return
    job["status"] = "running"
    try:
        from huggingface_hub import snapshot_download  # imported lazily (heavy)
        dest = root / repo.split("/")[-1]
        # snapshot_download is blocking; run it off the event loop. Ambient HF
        # auth (HF_TOKEN / stored token) is used automatically. hf_transfer is
        # left OFF (it can hang on large files); auth is what avoids rate limits.
        await asyncio.to_thread(snapshot_download, repo_id=repo, local_dir=str(dest))
        job["status"] = "done"
    except asyncio.CancelledError:
        job.update(status="error", error="cancelled")
        raise
    except Exception as exc:
        job.update(status="error", error=f"download failed: {exc}")
    finally:
        job.pop("task", None)


def _prune_jobs() -> None:
    for jid in list(_JOBS):
        if len(_JOBS) <= _JOB_LIMIT:
            break
        if _JOBS[jid]["status"] in {"done", "error"}:
            _JOBS.pop(jid)


def public_job(job: dict) -> dict:
    """Job shape for the API, incl. live on-disk progress for a running download."""
    root = models_root()
    downloaded = 0
    if root is not None:
        downloaded = _dir_size(root / job["repo"].split("/")[-1])
    return {
        "id": job["id"], "repo": job["repo"], "status": job["status"],
        "error": job.get("error"), "downloaded_bytes": downloaded,
    }


def get_job(jid: str) -> dict | None:
    job = _JOBS.get(jid)
    return public_job(job) if job else None


def remove(repo_or_name: str) -> None:
    """Delete an installed model's folder. Accepts a repo id or its dir name."""
    root = models_root()
    if root is None:
        raise VoiceModelError("voice model management is unavailable")
    name = repo_or_name.split("/")[-1]
    if name not in _VALID_DIRS:
        raise VoiceModelError(f"unknown voice model '{repo_or_name}'")
    target = root / name
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
