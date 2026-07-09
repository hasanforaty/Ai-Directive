"""Text-to-speech — the voice modality seam.

Voice is deliberately OFF the chat token-stream contract: a TTS model returns a
waveform, not tokens, so it lives in its own subsystem instead of as a chat
Pattern. ``synthesize()`` dispatches to a swappable backend so the runtime can
change without touching the HTTP API or the UI:

  - ``comfyui``   — a local ComfyUI + ComfyUI-Qwen-TTS sidecar running the
                    open-weights Qwen3-TTS models. Private, GPU, the default.
  - ``dashscope`` — reserved slot for Alibaba's hosted ``qwen3-tts-flash`` via
                    the LiteLLM speech API. The seam is shaped for it; not wired.

Synthesis takes seconds (and, on the very first call, a model download), so a
request starts a background job and the UI polls. Audio is ephemeral: the job
registry is bounded and in-memory, produced files live under a scratch dir, and
the audio itself is never persisted. Saved *voices* (designed now, cloned later)
persist in the ``tts_voices`` table — only the reusable voice definition, never
the produced audio.

A ``voice`` is addressed by id: ``preset:<speaker>`` (a node speaker, or a bare
name for back-compat), ``designed:<db id>`` (a saved described voice), or
``cloned:<db id>`` (Phase 2). Cloned voices are first-party only and their
embedding is never exported over the API.

Covered by docs/backend/tts.md — update it in the same change as any edit here.
"""

import asyncio
import json
import uuid
from pathlib import Path

from . import config, db
from .providers import comfyui

_TEMPLATES_DIR = Path(__file__).resolve().parent / "tts_workflows"

# ComfyUI class_type keys the ComfyUI-Qwen-TTS node registers under. These are
# the `FB_Qwen3TTS*` prefixed names (verified via /object_info) — NOT the Python
# class names the node's README uses. They must match the template `class_type`s
# and are what /object_info introspection (speakers, seed detection) queries.
_NODE_CUSTOM = "FB_Qwen3TTSCustomVoice"
_NODE_DESIGN = "FB_Qwen3TTSVoiceDesign"
_NODE_CLONE = "FB_Qwen3TTSVoiceClone"

# Bounded in-memory job registry. Voice jobs are short-lived and disposable, so
# they never touch SQLite; the oldest finished ones are pruned past the cap.
_JOBS: dict[str, dict] = {}
_JOB_LIMIT = 64


class TtsError(RuntimeError):
    """A synthesis failure to surface to the user (bad setup, timeout, etc.)."""


def enabled() -> bool:
    return config.VOICE_ENABLED


# --- workflow assembly ------------------------------------------------------

def _load_template(name: str) -> dict:
    return json.loads((_TEMPLATES_DIR / f"{name}.json").read_text())


def _fill(node: object, subs: dict[str, object]) -> object:
    """Recursively replace sentinel string values with real inputs.

    Substituting by *value* (not string interpolation) keeps the graph valid
    JSON no matter what quotes/newlines the text contains.
    """
    if isinstance(node, dict):
        return {k: _fill(v, subs) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill(v, subs) for v in node]
    if isinstance(node, str) and node in subs:
        return subs[node]
    return node


def _graph(name: str, subs: dict[str, object]) -> dict:
    """Load a template, substitute sentinels, and drop ``_``-prefixed comment
    keys so only real nodes are sent to ComfyUI."""
    filled = _fill(_load_template(name), subs)
    return {k: v for k, v in filled.items() if not k.startswith("_")}


def _custom_voice_graph(text: str, voice: str, save_node: str | None = None) -> dict:
    return _graph("custom_voice", {
        "__TEXT__": text,
        "__SPEAKER__": voice,
        "__MODEL__": config.VOICE_MODEL,
        "__SAVE_NODE__": save_node or config.VOICE_SAVE_NODE,
    })


def _voice_design_graph(text: str, instruct: str, save_node: str | None = None) -> dict:
    return _graph("voice_design", {
        "__TEXT__": text, "__INSTRUCT__": instruct,
        "__SAVE_NODE__": save_node or config.VOICE_SAVE_NODE,
    })


def _voice_clone_graph(text: str, ref_filename: str, ref_text: str, save_node: str | None = None) -> dict:
    return _graph("voice_clone", {
        "__TEXT__": text,
        "__REF_FILENAME__": ref_filename,
        "__REF_TEXT__": ref_text,
        "__MODEL__": config.VOICE_MODEL,
        "__SAVE_NODE__": save_node or config.VOICE_SAVE_NODE,
    })


def _resolve_voice(voice: str) -> dict:
    """Parse a voice id into a synthesis spec.

    ``preset:<speaker>`` (or a bare speaker name), ``designed:<db id>`` (a saved
    described voice → its instruct + optional seed), or ``cloned:<db id>`` (a
    saved cloned voice → its reference audio path + transcript + optional seed).
    """
    voice = (voice or "").strip()
    kind, sep, rest = voice.partition(":")
    if sep and kind == "designed":
        row = db.get_tts_voice(int(rest)) if rest.isdigit() else None
        if not row or row["kind"] != "designed":
            raise TtsError(f"designed voice '{voice}' not found")
        return {"kind": "designed", "instruct": row.get("instruct") or "", "seed": row.get("seed")}
    if sep and kind == "cloned":
        row = db.get_tts_voice(int(rest)) if rest.isdigit() else None
        if not row or row["kind"] != "cloned":
            raise TtsError(f"cloned voice '{voice}' not found")
        return {"kind": "cloned", "ref_path": row.get("asset_path"),
                "ref_text": row.get("instruct") or "", "seed": row.get("seed")}
    return {"kind": "preset", "speaker": rest if (sep and kind == "preset") else voice}


# --- backends ---------------------------------------------------------------

async def synthesize(text: str, voice: str, seed: int | None = None,
                     save_node: str | None = None) -> tuple[bytes, str, int | None]:
    """Backend dispatch. Returns (audio_bytes, file_extension, effective_seed).

    ``effective_seed`` is the seed actually applied (echoed for reproducibility),
    or None when no seed was requested or the backend/node can't honour one.
    ``save_node`` overrides the ComfyUI save node (e.g. SaveAudioMP3 vs SaveAudio)
    so a caller can pick an output format; None uses ``config.VOICE_SAVE_NODE``.
    """
    backend = config.VOICE_BACKEND
    if backend == "comfyui":
        return await _comfyui_synthesize(text, voice, seed, save_node)
    raise TtsError(f"voice backend '{backend}' is not implemented yet")


async def _comfyui_synthesize(text: str, voice: str, seed: int | None,
                              save_node: str | None = None) -> tuple[bytes, str, int | None]:
    spec = _resolve_voice(voice)
    kind = spec["kind"]
    if kind == "designed":
        graph, node_key, node_class = _voice_design_graph(text, spec["instruct"], save_node), "voice_design", _NODE_DESIGN
        # A saved designed voice can carry its own seed; an explicit request wins.
        seed = seed if seed is not None else spec.get("seed")
    elif kind == "cloned":
        ref_path = spec.get("ref_path")
        if not ref_path or not Path(ref_path).exists():
            raise TtsError("cloned voice reference audio is missing")
        # Push the reference clip into ComfyUI's input dir, then LoadAudio it.
        ref_name = await comfyui.upload_audio(Path(ref_path).name, Path(ref_path).read_bytes())
        graph = _voice_clone_graph(text, ref_name, spec["ref_text"], save_node)
        node_key, node_class = "voice_clone", _NODE_CLONE
        seed = seed if seed is not None else spec.get("seed")
    else:
        graph, node_key, node_class = _custom_voice_graph(text, spec["speaker"], save_node), "custom_voice", _NODE_CUSTOM
    effective_seed: int | None = None
    # Seed handling is feature-detected: only send it if this node build accepts
    # one, so we never break setups whose node has no seed input.
    if seed is not None:
        if "seed" in comfyui.input_fields(await comfyui.object_info(node_class), node_class):
            graph[node_key]["inputs"]["seed"] = seed
            effective_seed = seed
    prompt_id = await comfyui.queue_prompt(graph, uuid.uuid4().hex)
    refs = await _await_audio(prompt_id)
    if not refs:
        raise TtsError(
            "ComfyUI finished but produced no audio — check the workflow template "
            "and that the ComfyUI-Qwen-TTS node is installed."
        )
    data = await comfyui.fetch_output(refs[0])
    ext = (Path(refs[0].get("filename", "")).suffix.lstrip(".") or "flac").lower()
    return data, ext, effective_seed


async def _await_audio(prompt_id: str) -> list[dict]:
    """Poll ComfyUI history until the prompt yields audio, errors, or times out."""
    interval = 0.6
    waited = 0.0
    while waited < config.VOICE_TIMEOUT:
        entry = (await comfyui.get_history(prompt_id)).get(prompt_id)
        if entry:
            refs = comfyui.audio_outputs(entry)
            if refs:
                return refs
            status = entry.get("status") or {}
            if status.get("status_str") == "error":
                raise TtsError(_history_error(status))
            if status.get("completed"):
                return []  # ran to completion with no audio output
        await asyncio.sleep(interval)
        waited += interval
    raise TtsError(f"ComfyUI synthesis timed out after {int(config.VOICE_TIMEOUT)}s")


def _history_error(status: dict) -> str:
    for msg in status.get("messages") or []:
        if isinstance(msg, (list, tuple)) and len(msg) == 2 and "error" in str(msg[0]).lower():
            detail = msg[1]
            if isinstance(detail, dict):
                return "ComfyUI execution error: " + str(
                    detail.get("exception_message") or detail.get("exception_type") or detail
                )
    return "ComfyUI reported an execution error"


# --- job lifecycle ----------------------------------------------------------

def start_job(text: str, voice: str, seed: int | None = None) -> dict:
    """Kick off a background synthesis and return the (pending) public job."""
    if not enabled():
        raise TtsError("voice is disabled (set AIDIR_VOICE_ENABLED=1)")
    text = (text or "").strip()
    if not text:
        raise TtsError("nothing to read: empty text")
    jid = uuid.uuid4().hex
    job: dict = {"id": jid, "status": "pending", "voice": voice, "seed": seed,
                 "error": None, "audio_path": None, "ext": None}
    _JOBS[jid] = job
    _prune_jobs()
    job["task"] = asyncio.create_task(_run_job(jid, text, voice, seed))
    return public_job(job)


async def _run_job(jid: str, text: str, voice: str, seed: int | None) -> None:
    job = _JOBS.get(jid)
    if job is None:
        return
    job["status"] = "running"
    try:
        data, ext, effective_seed = await synthesize(text, voice, seed)
        config.VOICE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = config.VOICE_OUTPUT_DIR / f"{jid}.{ext}"
        path.write_bytes(data)
        job.update(status="done", audio_path=str(path), ext=ext, seed=effective_seed)
    except asyncio.CancelledError:
        job.update(status="error", error="cancelled")
        raise
    except (TtsError, comfyui.ComfyUIError) as exc:
        job.update(status="error", error=str(exc))
    except Exception as exc:  # never leave a job stuck 'running'
        job.update(status="error", error=f"voice synthesis failed: {exc}")
    finally:
        job.pop("task", None)


def _prune_jobs() -> None:
    """Keep the registry bounded, dropping the oldest *finished* jobs first."""
    for jid in list(_JOBS):
        if len(_JOBS) <= _JOB_LIMIT:
            break
        if _JOBS[jid]["status"] in {"done", "error"}:
            _cleanup_file(_JOBS.pop(jid).get("audio_path"))


def _cleanup_file(path: str | None) -> None:
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass


def public_job(job: dict) -> dict:
    """The job shape the API returns — no internal task/path handles."""
    return {
        "id": job["id"],
        "status": job["status"],
        "voice": job.get("voice"),
        "seed": job.get("seed"),
        "error": job.get("error"),
        "audio_url": f"/api/tts/audio/{job['id']}" if job["status"] == "done" else None,
    }


def get_job(jid: str) -> dict | None:
    job = _JOBS.get(jid)
    return public_job(job) if job else None


def job_audio(jid: str) -> tuple[Path, str] | None:
    """(path, extension) for a finished job's audio file, else None."""
    job = _JOBS.get(jid)
    if not job or job["status"] != "done" or not job.get("audio_path"):
        return None
    return Path(job["audio_path"]), job.get("ext") or "flac"


# --- voices + status --------------------------------------------------------

async def available_voices() -> list[dict]:
    """Preset speakers for the picker.

    Prefer the node's real combo options (read live from ComfyUI so we never
    guess wrong); fall back to the configured defaults when the sidecar is
    unreachable, so the picker is never empty.
    """
    options = comfyui.combo_options(
        await comfyui.object_info(_NODE_CUSTOM), _NODE_CUSTOM, "speaker"
    )
    names = options or config.VOICE_PRESETS
    return [{"id": n, "label": n, "kind": "preset"} for n in names]


def default_voice() -> str:
    return f"preset:{config.VOICE_PRESETS[0]}" if config.VOICE_PRESETS else ""


def _public_voice(row: dict) -> dict:
    """A saved (designed/cloned) voice as a picker entry with a prefixed id."""
    return {"id": f"{row['kind']}:{row['id']}", "label": row["name"], "kind": row["kind"],
            "instruct": row.get("instruct"), "seed": row.get("seed"),
            "sensitive": bool(row.get("sensitive"))}


async def list_voices() -> list[dict]:
    """Every selectable voice: node presets (``preset:<speaker>``) first, then
    saved designed/cloned voices from the bank."""
    voices = [{"id": f"preset:{v['id']}", "label": v["label"], "kind": "preset"}
              for v in await available_voices()]
    voices.extend(_public_voice(r) for r in db.list_tts_voices())
    return voices


def create_designed_voice(name: str, instruct: str, seed: int | None = None) -> dict:
    """Persist a described ("designed") voice so it can be reused by id."""
    if not enabled():
        raise TtsError("voice is disabled (set AIDIR_VOICE_ENABLED=1)")
    name, instruct = (name or "").strip(), (instruct or "").strip()
    if not name or not instruct:
        raise TtsError("a designed voice needs both a name and a description")
    row = db.create_tts_voice(name, "designed", instruct=instruct, model=config.VOICE_MODEL, seed=seed)
    return _public_voice(row)


def create_cloned_voice(name: str, audio: bytes, filename: str, ref_text: str,
                        consent: bool, seed: int | None = None) -> dict:
    """Persist a cloned voice from a reference recording — **consent-gated**.

    The reference clip *is* the voice and is derived from a real person, so the
    row is flagged `sensitive` and its audio is never exported over the API (only
    read internally to synthesize). Stored under `VOICE_ASSETS_DIR`; `instruct`
    holds the reference transcript.
    """
    if not enabled():
        raise TtsError("voice is disabled (set AIDIR_VOICE_ENABLED=1)")
    if not consent:
        raise TtsError("cloning requires confirming you have consent to use this voice")
    name = (name or "").strip()
    if not name:
        raise TtsError("a cloned voice needs a name")
    if not audio:
        raise TtsError("a reference audio clip is required")
    if len(audio) > config.VOICE_MAX_REF_BYTES:
        raise TtsError(f"reference audio is too large (> {config.VOICE_MAX_REF_BYTES} bytes)")
    config.VOICE_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    ext = (Path(filename or "").suffix or ".wav").lower()
    asset = config.VOICE_ASSETS_DIR / f"{uuid.uuid4().hex}{ext}"
    asset.write_bytes(audio)
    row = db.create_tts_voice(name, "cloned", instruct=(ref_text or "").strip(),
                              model=config.VOICE_MODEL, seed=seed,
                              asset_path=str(asset), sensitive=True)
    return _public_voice(row)


def delete_voice(voice_id: str) -> None:
    """Delete a saved voice by its prefixed id. Presets aren't deletable; for a
    cloned voice the stored reference audio is removed too."""
    kind, sep, rest = (voice_id or "").partition(":")
    if not (sep and kind in {"designed", "cloned"} and rest.isdigit()):
        return
    row = db.get_tts_voice(int(rest))
    if row and row.get("asset_path"):
        _cleanup_file(row["asset_path"])
    db.delete_tts_voice(int(rest))


async def status() -> dict:
    """Whether voice is usable, for diagnostics and to gate the UI."""
    if not enabled():
        return {"enabled": False, "reachable": False, "backend": config.VOICE_BACKEND,
                "base": comfyui.comfyui_base(), "node_installed": False, "voices": []}
    reachable = await comfyui.is_reachable()
    node_installed = await comfyui.has_node(_NODE_CUSTOM) if reachable else False
    # Skip the node call when unreachable (its object_info would just time out);
    # presets fall back to config, and saved voices always come from the bank.
    presets = await available_voices() if reachable else [
        {"id": n, "label": n, "kind": "preset"} for n in config.VOICE_PRESETS]
    voices = [{"id": f"preset:{p['id']}", "label": p["label"], "kind": "preset"} for p in presets]
    voices.extend(_public_voice(r) for r in db.list_tts_voices())
    return {"enabled": True, "reachable": reachable, "backend": config.VOICE_BACKEND,
            "base": comfyui.comfyui_base(), "node_installed": node_installed, "voices": voices}
