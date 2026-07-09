"""Runtime configuration, loaded from .env (with sane local-first defaults)."""

import os
from pathlib import Path

from dotenv import load_dotenv

# Load backend/.env if present. Real env vars always win over the file.
BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

# Where conversations/messages/settings live. One file, zero setup.
DB_PATH = BACKEND_DIR / "data" / "app.db"

# Default Ollama host. Stored settings (see db.get_setting) override this at
# runtime so you can re-point at your PC from the UI without editing files.
DEFAULT_OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# How big a context window we ask Ollama for. Ollama's default is tiny (2048)
# and it SILENTLY drops old tokens past it — the cause of local models
# "forgetting". We set this explicitly; the context manager budgets to it.
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "8192"))

# How long Ollama keeps a model loaded after a request. Ollama's default (~5m)
# means the next turn after a short pause pays a 10s+ cold reload; we ask for
# longer. Set to "" to fall back to the daemon default, "-1" for resident.
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")

# Per-member cut-off for fan-out rounds (council members, group participants).
# One hung or cold-loading model must not block the whole round; after this
# many seconds the member is cancelled and the round proceeds with the answers
# received. 0 disables the cut-off.
MEMBER_TIMEOUT_SECONDS = float(os.getenv("AIDIR_MEMBER_TIMEOUT_SECONDS", "180"))

# Tokens we hold back from the window for the model's reply + prompt overhead.
RESPONSE_RESERVE_TOKENS = int(os.getenv("RESPONSE_RESERVE_TOKENS", "1200"))

ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173").split(",")
    if o.strip()
]

# --- RAG (retrieval over your documents) ------------------------------------
# Ollama embedding model (pull once: `ollama pull nomic-embed-text`). Vectors are
# stored in the existing SQLite; retrieval is cosine KNN in Python (local scale).
RAG_EMBED_MODEL = os.getenv("AIDIR_RAG_EMBED_MODEL", "nomic-embed-text")
RAG_EMBED_TIMEOUT = float(os.getenv("AIDIR_RAG_EMBED_TIMEOUT", "60"))
# Chunking: ~chars per chunk and overlap between consecutive chunks.
RAG_CHUNK_CHARS = int(os.getenv("AIDIR_RAG_CHUNK_CHARS", "1200"))
RAG_CHUNK_OVERLAP = int(os.getenv("AIDIR_RAG_CHUNK_OVERLAP", "150"))
# Default number of chunks a retrieve returns.
RAG_TOP_K = int(os.getenv("AIDIR_RAG_TOP_K", "5"))
# Rewrite follow-up questions into standalone retrieval queries using recent
# chat history before grounding ("what about the second one?" retrieves nothing
# verbatim). One short temperature-0 call on the already-selected chat model;
# fails open to the raw question. Set 0/false to disable.
RAG_QUERY_REWRITE = os.getenv("AIDIR_RAG_QUERY_REWRITE", "1").strip().lower() not in {"0", "false", "no", ""}
# Above this many chunks, retrieval narrows candidates through the SQLite
# FTS5/sqlite-vec indexes instead of scoring every chunk in Python. Small
# corpora keep the exact full scan (identical results, no index dependency).
RAG_SCAN_LIMIT = int(os.getenv("AIDIR_RAG_SCAN_LIMIT", "400"))
# Contextual retrieval (opt-in): when an ingest asks for it, each chunk gets a
# short model-generated context situating it in its document, embedded and
# indexed with the chunk (the original text is what users see). This is the
# default model for that generation; requests may override per ingest.
RAG_CONTEXT_MODEL = os.getenv("AIDIR_RAG_CONTEXT_MODEL", "")
# Optional LLM reranker: when set (env default here, runtime setting wins), the
# hybrid top candidates are re-scored by this model before the final top-k.
RAG_RERANK_MODEL = os.getenv("AIDIR_RAG_RERANK_MODEL", "")

# Name conversations from their first exchange with one short model call
# (fire-and-forget; the first-message prefix stays on failure). Set 0 to keep
# raw first-message titles.
AUTO_TITLES = os.getenv("AIDIR_AUTO_TITLES", "1").strip().lower() not in {"0", "false", "no", ""}

# --- Second Mind memory -----------------------------------------------------
# Long-lived user/project notes. Markdown files are the source of truth; SQLite
# stores a derived index so search, recall, and review queues stay fast.
MEMORY_DIR = Path(os.getenv("AIDIR_MEMORY_DIR", str(BACKEND_DIR.parent / "memory")))
PROJECT_MEMORY_DIRNAME = os.getenv("AIDIR_PROJECT_MEMORY_DIRNAME", ".aidir/memory")
MEMORY_TOP_K = int(os.getenv("AIDIR_MEMORY_TOP_K", "5"))

# --- web access (search + fetch tools) --------------------------------------
# Self-hosted SearXNG endpoint for web_search (no third-party key). Empty → the
# search tool reports "not configured". Run `docker compose --profile search up`
# or point at your own instance.
SEARXNG_URL = os.getenv("AIDIR_SEARXNG_URL", "").rstrip("/")
# Master off-switch for the web tools (egress control).
WEB_ENABLED = os.getenv("AIDIR_WEB_ENABLED", "1") not in ("0", "false", "False", "")
# Hard timeout (s) so a slow/hostile server can't hang a turn.
WEB_TIMEOUT = float(os.getenv("AIDIR_WEB_TIMEOUT", "10"))
# Caps so a huge page can't blow up memory / the model's context.
WEB_FETCH_MAX_BYTES = int(os.getenv("AIDIR_WEB_FETCH_MAX_BYTES", str(2_000_000)))
WEB_FETCH_MAX_CHARS = int(os.getenv("AIDIR_WEB_FETCH_MAX_CHARS", "20000"))

# --- sandbox (Phase 4) ------------------------------------------------------
# The container image agent code / commands run inside. Override with a custom
# image that has your toolchain (python+node etc.). python:3.11-slim is a safe,
# widely-available default.
SANDBOX_IMAGE = os.getenv("AIDIR_SANDBOX_IMAGE", "python:3.11-slim")
# Resource ceilings for each sandboxed run.
SANDBOX_CPUS = os.getenv("AIDIR_SANDBOX_CPUS", "1")
SANDBOX_MEMORY = os.getenv("AIDIR_SANDBOX_MEMORY", "1g")
SANDBOX_PIDS = os.getenv("AIDIR_SANDBOX_PIDS", "256")
SANDBOX_TIMEOUT = int(os.getenv("AIDIR_SANDBOX_TIMEOUT", "60"))
# Optional non-root user for sandbox containers, e.g. "1000:1000". Empty = unset
# (image default). Off by default because a forced uid can break writes to the
# bind-mounted /work on Linux when the host folder's owner differs.
SANDBOX_USER = os.getenv("AIDIR_SANDBOX_USER", "")
# Route the workflow `code` step through the sandbox when Docker is available.
# Off by default so local dev keeps working without Docker; on in the container.
SANDBOX_CODE_STEP = os.getenv("AIDIR_SANDBOX_CODE_STEP", "0") == "1"
# Where agent build/run workspaces live (one folder per session).
WORKSPACES_DIR = Path(os.getenv("AIDIR_WORKSPACES_DIR", str(BACKEND_DIR.parent / "workspaces")))
# Optional user-editable persona/role definitions. Built-in role markdown lives
# in app/agents/personas; files in this directory override built-ins by name.
AGENT_ROLES_DIR = Path(os.getenv("AIDIR_AGENT_ROLES_DIR", str(BACKEND_DIR.parent / "agent-roles")))
# Optional user-editable SKILL.md definitions. Built-in reviewed skills live in
# backend/skills; files in this directory override/add local skills by name.
SKILLS_DIR = Path(os.getenv("AIDIR_SKILLS_DIR", str(BACKEND_DIR.parent / "skills")))
# Quarantine for externally fetched role/skill markdown before explicit install.
IMPORT_QUARANTINE_DIR = Path(os.getenv("AIDIR_IMPORT_QUARANTINE_DIR", str(BACKEND_DIR.parent / "import-review")))

# Where GGUFs downloaded from a URL are saved before being imported into Ollama.
# A plain, movable folder (like ./models) — back it up or relocate it freely.
# In Docker this must be a WRITABLE mount (unlike ./imports which is read-only).
MODEL_DOWNLOADS_DIR = Path(
    os.getenv("AIDIR_MODEL_DOWNLOADS_DIR", str(BACKEND_DIR.parent / "model-downloads"))
)
# Direct GGUF URL downloads are user-supplied network fetches. Keep them bounded
# separately from small web_fetch requests because model files are intentionally
# large but still must not be infinite.
MODEL_DOWNLOAD_TIMEOUT = float(os.getenv("AIDIR_MODEL_DOWNLOAD_TIMEOUT", "60"))
MODEL_DOWNLOAD_MAX_BYTES = int(os.getenv("AIDIR_MODEL_DOWNLOAD_MAX_BYTES", str(80_000_000_000)))

# Browser-uploaded chat attachments. These are transient local files referenced
# by id from `/api/chat`; they are not secrets and can be deleted between runs.
CHAT_ATTACHMENTS_DIR = Path(
    os.getenv("AIDIR_CHAT_ATTACHMENTS_DIR", str(BACKEND_DIR / "data" / "chat-attachments"))
)
CHAT_ATTACHMENT_RETENTION_DAYS = int(os.getenv("AIDIR_CHAT_ATTACHMENT_RETENTION_DAYS", "30"))

# --- voice (text-to-speech) -------------------------------------------------
# A separate modality from chat: a TTS model returns audio, not tokens, so voice
# is its own subsystem (see app/tts.py) rather than a chat Pattern. OFF by
# default (opt-in) so local-first stays zero-config and no GPU is touched unless
# explicitly asked for.
VOICE_ENABLED = os.getenv("AIDIR_VOICE_ENABLED", "0").strip().lower() not in {"0", "false", "no", ""}
# Which synthesis backend the seam dispatches to. "comfyui" drives a local
# ComfyUI + ComfyUI-Qwen-TTS sidecar (open-weights Qwen3-TTS); "dashscope" is a
# reserved slot for the hosted qwen3-tts-flash API and is not wired yet.
VOICE_BACKEND = os.getenv("AIDIR_VOICE_BACKEND", "comfyui")
# The local ComfyUI sidecar (github.com/Comfy-Org/ComfyUI) that runs the models.
# Default is a stock local ComfyUI; point at your own instance from the env. A
# UI-saved "comfyui_base" setting overrides this at runtime (see providers/comfyui).
COMFYUI_BASE = os.getenv("AIDIR_COMFYUI_BASE", "http://localhost:8188").rstrip("/")
# Path to ComfyUI's `models` directory on the LOCAL filesystem, for in-app voice
# model management (download/remove Qwen3-TTS repos under `<dir>/qwen-tts/`).
# Empty → fall back to ~/ComfyUI/models if it exists, else management is
# unavailable (e.g. ComfyUI runs on another machine — manage there instead).
COMFYUI_MODELS_DIR = os.getenv("AIDIR_COMFYUI_MODELS_DIR", "")
# Which Qwen3-TTS size the workflow templates request where they expose a
# `model_choice` (0.6B is fast; VoiceDesign needs 1.7B). Substituted into templates.
VOICE_MODEL = os.getenv("AIDIR_VOICE_MODEL", "0.6B")
# The ComfyUI node that writes the final audio file. SaveAudio emits FLAC by
# default; SaveAudioMP3 / SaveAudioWAV also work. The served MIME follows the
# file extension ComfyUI reports, so this only needs to name an installed node.
VOICE_SAVE_NODE = os.getenv("AIDIR_VOICE_SAVE_NODE", "SaveAudio")
# Hard cap (s) on one synthesis. Generous because the FIRST call may download the
# model weights from Hugging Face; steady-state synthesis is a few seconds.
VOICE_TIMEOUT = float(os.getenv("AIDIR_VOICE_TIMEOUT", "240"))
# Fallback preset speaker names for the picker when the node can't be
# introspected. The real list is read live from ComfyUI's /object_info for the
# CustomVoiceNode; these only seed the UI when the sidecar is unreachable. The
# defaults are the ComfyUI-Qwen-TTS CustomVoiceNode speakers.
VOICE_PRESETS = [v.strip() for v in os.getenv(
    "AIDIR_VOICE_PRESETS",
    "Aiden,Dylan,Eric,Ono_anna,Ryan,Serena,Sohee,Uncle_fu,Vivian").split(",") if v.strip()]
# Where produced audio files are written before being streamed to the browser.
# Ephemeral: safe to delete between runs (audio is cheap to re-synthesize).
VOICE_OUTPUT_DIR = Path(os.getenv("AIDIR_VOICE_OUTPUT_DIR", str(BACKEND_DIR / "data" / "tts")))
# Persistent store for cloned-voice reference audio (Phase 2). Unlike produced
# audio this is kept — it *is* the voice. A cloned voice is derived from a real
# person's recording, so these files are sensitive and never exported over the API.
VOICE_ASSETS_DIR = Path(os.getenv("AIDIR_VOICE_ASSETS_DIR", str(BACKEND_DIR / "data" / "voice-assets")))
# Cap on an uploaded reference-audio clip (bytes). A few seconds of speech is plenty.
VOICE_MAX_REF_BYTES = int(os.getenv("AIDIR_VOICE_MAX_REF_BYTES", str(20_000_000)))

# --- remote node serving ----------------------------------------------------
# When AIDIR_NODE_TOKEN is set, this app can act as a stateless remote inference
# node for another trusted AI Directive controller. The controller owns context,
# persistence, tools, and workspaces; the node only lists local models and runs
# one completion at a time.
NODE_TOKEN = os.getenv("AIDIR_NODE_TOKEN", "")
NODE_ID = os.getenv("AIDIR_NODE_ID", os.getenv("AIDIR_NODE_NAME", "ai-directive-node"))
NODE_NAME = os.getenv("AIDIR_NODE_NAME", NODE_ID)
NODE_PROTOCOL_VERSION = 1

# --- Anthropic-compatible local adapter ------------------------------------
# Optional compatibility endpoint for external tools that can speak Anthropic's
# `/v1/messages` shape. It is intentionally token-protected and local-model-only
# by default so the app cannot become an accidental paid-key/cloud relay.
ANTHROPIC_COMPAT_TOKEN = os.getenv("AIDIR_ANTHROPIC_COMPAT_TOKEN", "")
ANTHROPIC_COMPAT_ALLOW_CLOUD = os.getenv("AIDIR_ANTHROPIC_COMPAT_ALLOW_CLOUD", "0") == "1"


def browse_roots() -> list[Path]:
    """Folders the in-app file picker may browse (the backend's filesystem).

    Defaults to the user's home + the project dir locally. In Docker, set
    BROWSE_ROOTS (colon- or comma-separated) to the mounted folders, e.g.
    "/imports:/root/.ollama". Only paths under a root are listable, so the
    picker can't wander the whole container/host.
    """
    env = os.getenv("BROWSE_ROOTS", "")
    raw = [r.strip() for r in env.replace(":", ",").split(",") if r.strip()]
    if not raw:
        raw = [str(Path.home()), str(BACKEND_DIR.parent)]
    roots, seen = [], set()
    for r in raw:
        p = Path(r).expanduser()
        try:
            p = p.resolve()
        except OSError:
            continue
        if p.is_dir() and str(p) not in seen:
            seen.add(str(p))
            roots.append(p)
    return roots


KEYCHAIN_SERVICE = "ai-directive"
# Providers that authenticate with an API key (encrypted in secret_store, managed
# in Settings). `ollama` is the cloud key (ollama.com): local Ollama still uses the
# host setting, but Ollama Cloud models — via the same daemon or the cloud API
# directly — need this key. Same plumbing as the other providers, for free.
_PROVIDER_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "ollama": "OLLAMA_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}

# OpenAI-compatible base URL for Ollama Cloud (used with OLLAMA_API_KEY).
OLLAMA_CLOUD_BASE = os.getenv("AIDIR_OLLAMA_CLOUD_BASE", "https://ollama.com/v1")
# OpenAI-compatible base URL for OpenRouter.
OPENROUTER_BASE = os.getenv("AIDIR_OPENROUTER_BASE", "https://openrouter.ai/api/v1")
def provider_env(provider: str) -> str | None:
    if provider in _PROVIDER_ENV:
        return _PROVIDER_ENV[provider]
    try:
        from . import provider_profiles
        return provider_profiles.env_name(provider)
    except Exception:
        return None


def provider_names() -> list[str]:
    names = list(_PROVIDER_ENV)
    try:
        from . import provider_profiles
        names.extend(pid for pid in provider_profiles.provider_metadata() if pid not in names)
    except Exception:
        pass
    return names


def _from_keychain(env_name: str) -> str | None:
    """Read a secret from the OS keychain, if `keyring` is available.

    Preferred over plaintext .env. Degrades gracefully (returns None) when
    keyring isn't installed or no backend is configured, so .env still works.
    """
    try:
        import keyring
        return keyring.get_password(KEYCHAIN_SERVICE, env_name) or None
    except Exception:
        return None


def cloud_api_keys() -> dict[str, str | None]:
    """The cloud keys we currently know about, by provider.

    Resolution order: provider env var → encrypted app DB secret → OS keychain
    legacy fallback → None. Encrypted DB secrets require
    AI_DIRECTIVE_SECRETS_KEY in the backend environment.
    """
    out: dict[str, str | None] = {}
    for provider in provider_names():
        env_name = provider_env(provider)
        if not env_name:
            continue
        out[provider] = os.getenv(env_name) or _from_encrypted_secret(provider) or _from_keychain(env_name)
    return out


def _from_encrypted_secret(provider: str) -> str | None:
    try:
        from . import db, secret_store
        row = db.get_provider_secret(provider)
        if not row:
            return None
        return secret_store.decrypt_secret(row["ciphertext"])
    except Exception:
        return None


def provider_key_status() -> dict[str, dict[str, object]]:
    """Safe-to-return status for the settings UI. Never includes key values."""
    try:
        from . import db, secret_store
        stored = {row["provider"]: row for row in db.list_provider_secrets()}
        key_ready = secret_store.key_configured()
    except Exception:
        stored = {}
        key_ready = False

    status: dict[str, dict[str, object]] = {}
    try:
        from . import provider_profiles
        metadata = provider_profiles.provider_metadata()
    except Exception:
        metadata = {}

    for provider in provider_names():
        env_name = provider_env(provider)
        if not env_name:
            continue
        row = stored.get(provider)
        if os.getenv(env_name):
            source = "env"
            present = True
        elif row:
            if not key_ready:
                source = "locked"
                present = False
            else:
                try:
                    from . import secret_store
                    present = bool(secret_store.decrypt_secret(row["ciphertext"]))
                    source = "encrypted" if present else "invalid"
                except Exception:
                    present = False
                    source = "invalid"
        elif _from_keychain(env_name):
            source = "keychain"
            present = True
        else:
            source = "none"
            present = False
        status[provider] = {
            "env_name": env_name,
            "label": metadata.get(provider, {}).get("label"),
            "hint": metadata.get(provider, {}).get("hint"),
            "custom": bool(metadata.get(provider, {}).get("custom")),
            "present": present,
            "source": source,
            "stored": row is not None,
            "editable": key_ready,
        }
    return status


# --- observability (optional, opt-in) ---------------------------------------
# Langfuse traces every model call (tokens, latency, cost) when configured.
# It is OFF unless you provide keys, so local-first stays zero-config. Keys
# resolve env var → OS keychain → None, exactly like the cloud keys above.
# Self-host Langfuse (default below) or point LANGFUSE_HOST at the cloud.
_LANGFUSE_ENV = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


def langfuse_settings() -> dict[str, str | None]:
    """Resolved Langfuse config: the two keys (or None) plus the host."""
    out: dict[str, str | None] = {
        name: os.getenv(name) or _from_keychain(name) for name in _LANGFUSE_ENV
    }
    out["LANGFUSE_HOST"] = os.getenv("LANGFUSE_HOST", "http://localhost:3000")
    return out


def observability_enabled() -> bool:
    """True only when both Langfuse keys are present (env or keychain)."""
    s = langfuse_settings()
    return bool(s["LANGFUSE_PUBLIC_KEY"] and s["LANGFUSE_SECRET_KEY"])
