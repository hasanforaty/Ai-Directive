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

from . import config, db, provider_profiles, remote_nodes
from .providers import agentrouter, ollama, openrouter

# Cloud models the user has deactivated (so they don't clutter the pickers) are
# remembered here as a JSON id-list in the settings table.
_CLOUD_DISABLED_KEY = "cloud_models_disabled"
_CLOUD_ENABLED_KEY = "cloud_models_enabled"
_ROUTE_TAG_ORDER = [
    "local",
    "remote-node",
    "cloud",
    "direct",
    "gateway",
    "hosted",
    "private",
    "no-api-key",
    "free",
    "paid",
    "tools",
    "vision",
    "high-context",
]


def _disabled_cloud() -> set[str]:
    try:
        raw = db.get_setting(_CLOUD_DISABLED_KEY)
        return set(json.loads(raw)) if raw else set()
    except Exception:
        return set()


def _enabled_cloud() -> set[str]:
    try:
        raw = db.get_setting(_CLOUD_ENABLED_KEY)
        return set(json.loads(raw)) if raw else set()
    except Exception:
        return set()


def cloud_model_enabled(model_id: str, *, default: bool = True) -> bool:
    if model_id in _enabled_cloud():
        return True
    if model_id in _disabled_cloud():
        return False
    return default


def set_cloud_model_enabled(model_id: str, enabled: bool) -> None:
    disabled = _disabled_cloud()
    enabled_ids = _enabled_cloud()
    if enabled:
        enabled_ids.add(model_id)
        disabled.discard(model_id)
    else:
        disabled.add(model_id)
        enabled_ids.discard(model_id)
    db.set_setting(_CLOUD_DISABLED_KEY, json.dumps(sorted(disabled)))
    db.set_setting(_CLOUD_ENABLED_KEY, json.dumps(sorted(enabled_ids)))


def _route_tags(model: dict) -> list[str]:
    tags = set(model.get("route_tags") or [])
    provider = model.get("provider")
    model_type = model.get("type")

    if model.get("remote"):
        tags.update({"remote-node", "private"})
    elif provider == "ollama" and model_type == "local":
        tags.update({"local", "private", "no-api-key"})
    elif model_type == "cloud":
        tags.add("cloud")
        if provider in {"openrouter", "agentrouter"} or model.get("gateway") or "gateway" in tags:
            tags.add("gateway")
        else:
            tags.add("direct")
        if provider == "ollama":
            tags.add("hosted")

    if model.get("free"):
        tags.add("free")
    if model.get("paid"):
        tags.add("paid")
    if model.get("tools"):
        tags.add("tools")
    if model.get("vision"):
        tags.add("vision")
    try:
        if int(model.get("context_length") or 0) >= 100_000:
            tags.add("high-context")
    except (TypeError, ValueError):
        pass

    return sorted(tags, key=lambda tag: (_ROUTE_TAG_ORDER.index(tag) if tag in _ROUTE_TAG_ORDER else len(_ROUTE_TAG_ORDER), tag))


def _with_route_metadata(models: list[dict]) -> list[dict]:
    return [{**m, "route_tags": _route_tags(m)} for m in models]


def _with_enabled(models: list[dict]) -> list[dict]:
    return [
        {
            **m,
            "enabled": cloud_model_enabled(m["id"], default=m.get("default_enabled", True)),
            "route_tags": _route_tags(m),
        }
        for m in models
    ]


async def list_cloud_catalog() -> list[dict]:
    """Every Ollama Cloud model (incl. deactivated) + its `enabled` flag — for the
    Models-page management view: every **available** cloud model — Ollama Cloud
    (when its key is set) plus the curated catalog models whose provider key is
    set (OpenAI/Anthropic/Gemini) — each with its `enabled` flag. Empty when no
    cloud key is configured at all."""
    keys = config.cloud_api_keys()
    ollama_key = keys.get("ollama")
    openrouter_key = keys.get("openrouter")
    agentrouter_key = keys.get("agentrouter")
    ollama_cloud = await ollama.list_cloud_models(ollama_key) if ollama_key else []
    openrouter_models = await openrouter.list_models(openrouter_key) if openrouter_key else []
    agentrouter_models = await agentrouter.list_models(agentrouter_key) if agentrouter_key else []
    custom_models = await provider_profiles.list_models(keys)
    curated = [m for m in _cloud_models() if m["available"]]
    return _with_enabled(ollama_cloud + openrouter_models + agentrouter_models + custom_models + curated)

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
                "upstream_provider": m["provider"],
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
    openrouter_models: list[dict] = []
    agentrouter_models: list[dict] = []
    keys = config.cloud_api_keys()
    ollama_key = keys.get("ollama")
    if ollama_key:
        ollama_cloud = await ollama.list_cloud_models(ollama_key)
    openrouter_key = keys.get("openrouter")
    if openrouter_key:
        openrouter_models = await openrouter.list_models(openrouter_key)
    agentrouter_key = keys.get("agentrouter")
    if agentrouter_key:
        agentrouter_models = await agentrouter.list_models(agentrouter_key)
    custom_models = await provider_profiles.list_models(keys)
    remote_models = await remote_nodes.list_models()
    # Any deactivated cloud model (Ollama Cloud OR a keyed provider's catalog
    # model) is hidden from the pickers — manage on the Models page.
    cloud = [
        m
        for m in (ollama_cloud + openrouter_models + agentrouter_models + custom_models + _cloud_models())
        if cloud_model_enabled(m["id"], default=m.get("default_enabled", True))
    ]
    return _with_route_metadata(local + cloud + remote_models)


def resolve(model_id: str) -> dict:
    """Map a model id to LiteLLM acompletion kwargs."""
    if remote_nodes.is_remote_model_id(model_id):
        raise ValueError("remote model ids are routed by model_runtime.acompletion")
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
    if model_id.startswith("openrouter/"):
        # OpenRouter via its OpenAI-compatible endpoint + the OpenRouter API key.
        name = model_id[len("openrouter/"):]
        key = config.cloud_api_keys().get("openrouter")
        return {
            "model": f"openai/{name}",
            "api_base": config.OPENROUTER_BASE,
            **({"api_key": key} if key else {}),
        }
    if model_id.startswith("agentrouter/"):
        # AgentRouter via its OpenAI-compatible endpoint + the AgentRouter token.
        name = model_id[len("agentrouter/"):]
        key = config.cloud_api_keys().get("agentrouter")
        return {
            "model": f"openai/{name}",
            "api_base": config.AGENTROUTER_BASE,
            **({"api_key": key} if key else {}),
        }
    if provider_profiles.is_custom_model_id(model_id):
        provider, _name = provider_profiles.split_model_id(model_id)
        key = config.cloud_api_keys().get(provider)
        return provider_profiles.resolve(model_id, key)
    # Cloud ids are already valid LiteLLM model strings. Pass the resolved key
    # explicitly so encrypted app-stored keys do not need to be exported.
    provider = next((m["provider"] for m in CLOUD_CATALOG if m["id"] == model_id), None)
    key = config.cloud_api_keys().get(provider or "")
    return {"model": model_id, **({"api_key": key} if key else {})}
