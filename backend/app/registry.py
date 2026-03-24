"""The model hub: the single source of truth for "what can I chat with?"

A model entry the UI sees:
    {id, label, provider, type: local|cloud, available, chat}

`chat` is False for embedding-only local models (e.g. nomic-embed-text), which
can't do chat completions. Chat/council/group/agent selectors and the workflow
planner skip non-chat models; RAG still uses them via config.RAG_EMBED_MODEL.

resolve(model_id) turns our stable id into the keyword args LiteLLM needs,
so the rest of the app never has to know provider-specific details.
"""

import json

from . import config, db
from .providers import ollama

# Cloud models the user has deactivated (so they don't clutter the pickers) are
# remembered here as a JSON id-list in the settings table.
_CLOUD_DISABLED_KEY = "cloud_models_disabled"


def _disabled_cloud() -> set[str]:
    try:
        raw = db.get_setting(_CLOUD_DISABLED_KEY)
        return set(json.loads(raw)) if raw else set()
    except Exception:
        return set()


def cloud_model_enabled(model_id: str) -> bool:
    return model_id not in _disabled_cloud()


def set_cloud_model_enabled(model_id: str, enabled: bool) -> None:
    disabled = _disabled_cloud()
    disabled.discard(model_id) if enabled else disabled.add(model_id)
    db.set_setting(_CLOUD_DISABLED_KEY, json.dumps(sorted(disabled)))


async def list_cloud_catalog() -> list[dict]:
    """Every Ollama Cloud model (incl. deactivated) + its `enabled` flag — for the
    Models-page management view: every **available** cloud model — Ollama Cloud
    (when its key is set) plus the curated catalog models whose provider key is
    set (OpenAI/Anthropic/Gemini) — each with its `enabled` flag. Empty when no
    cloud key is configured at all."""
    key = config.cloud_api_keys().get("ollama")
    ollama_cloud = await ollama.list_cloud_models(key) if key else []
    curated = [m for m in _cloud_models() if m["available"]]
    return [{**m, "enabled": cloud_model_enabled(m["id"])}
            for m in (ollama_cloud + curated)]

# Curated cloud catalog. Edit freely — these are just the defaults that show up
# when the matching API key is present. ids double as LiteLLM model strings.
CLOUD_CATALOG = [
    {"id": "gpt-4o", "label": "GPT-4o", "provider": "openai"},
    {"id": "gpt-4o-mini", "label": "GPT-4o mini", "provider": "openai"},
    {"id": "anthropic/claude-opus-4-8", "label": "Claude Opus 4.8", "provider": "anthropic"},
    {"id": "anthropic/claude-sonnet-4-6", "label": "Claude Sonnet 4.6", "provider": "anthropic"},
    {"id": "anthropic/claude-haiku-4-5-20251001", "label": "Claude Haiku 4.5", "provider": "anthropic"},
    {"id": "gemini/gemini-2.0-flash", "label": "Gemini 2.0 Flash", "provider": "gemini"},
    {"id": "gemini/gemini-1.5-pro", "label": "Gemini 1.5 Pro", "provider": "gemini"},
]


def _cloud_models() -> list[dict]:
    keys = config.cloud_api_keys()
    out = []
    for m in CLOUD_CATALOG:
        out.append(
            {
                "id": m["id"],
                "label": m["label"],
                "provider": m["provider"],
                "type": "cloud",
                # Only usable once the provider's key is set.
                "available": keys.get(m["provider"]) is not None,
                # Cloud catalog is curated chat models.
                "chat": True,
            }
        )
    return out


async def list_models() -> list[dict]:
    """All models, local first. Includes unavailable cloud ones (greyed out in UI).

    Ollama **Cloud** models (typed `cloud`, provider `ollama`) are listed when an
    Ollama API key is set — so they appear without `ollama signin` or a local pull.
    """
    local = await ollama.list_local_models()
    ollama_cloud: list[dict] = []
    ollama_key = config.cloud_api_keys().get("ollama")
    if ollama_key:
        ollama_cloud = await ollama.list_cloud_models(ollama_key)
    # Any deactivated cloud model (Ollama Cloud OR a keyed provider's catalog
    # model) is hidden from the pickers — manage on the Models page.
    disabled = _disabled_cloud()
    cloud = [m for m in (ollama_cloud + _cloud_models()) if m["id"] not in disabled]
    return local + cloud


def resolve(model_id: str) -> dict:
    """Map a model id to LiteLLM acompletion kwargs."""
    if model_id.startswith("ollamacloud/"):
        # Ollama Cloud via the OpenAI-compatible endpoint + the Ollama API key.
        name = model_id[len("ollamacloud/"):]
        key = config.cloud_api_keys().get("ollama")
        return {"model": f"openai/{name}", "api_base": config.OLLAMA_CLOUD_BASE,
                **({"api_key": key} if key else {})}
    if model_id.startswith("ollama/"):
        name = model_id[len("ollama/"):]
        return {
            # ollama_chat/ is LiteLLM's chat-tuned Ollama path.
            "model": f"ollama_chat/{name}",
            "api_base": ollama.ollama_host(),
            # Explicit context size so Ollama doesn't silently truncate old turns.
            "num_ctx": config.OLLAMA_NUM_CTX,
        }
    # Cloud ids are already valid LiteLLM model strings. Pass the resolved key
    # explicitly so encrypted app-stored keys do not need to be exported.
    provider = next((m["provider"] for m in CLOUD_CATALOG if m["id"] == model_id), None)
    key = config.cloud_api_keys().get(provider or "")
    return {"model": model_id, **({"api_key": key} if key else {})}
