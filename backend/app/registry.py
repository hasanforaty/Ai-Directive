"""The model hub: the single source of truth for "what can I chat with?"

A model entry the UI sees:
    {id, label, provider, type: local|cloud, available, chat}

`chat` is False for embedding-only local models (e.g. nomic-embed-text), which
can't do chat completions. Chat/council/group/agent selectors and the workflow
planner skip non-chat models; RAG still uses them via config.RAG_EMBED_MODEL.

resolve(model_id) turns our stable id into the keyword args LiteLLM needs,
so the rest of the app never has to know provider-specific details.
"""

import asyncio
import json
import os
import time
from typing import Awaitable, Callable

from . import config, db, provider_profiles, remote_nodes
from .providers import ollama, openrouter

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


# Cloud/remote catalog fetches hit live provider APIs (ollama.com, OpenRouter,
# custom profiles, remote nodes). They are cached briefly so hot paths — the
# model picker, page loads, diagnostics — don't pay seconds of network latency
# on every call. Local Ollama listing stays uncached (it's a ~ms LAN call and
# must reflect pulls/removals immediately).
_CATALOG_TTL_SECONDS = float(os.getenv("MODEL_CATALOG_TTL_SECONDS", "30"))
_catalog_cache: dict[str, tuple[float, list[dict]]] = {}


def invalidate_model_cache() -> None:
    """Drop cached provider catalogs (call after key/profile/node changes)."""
    _catalog_cache.clear()


async def _cached_catalog(source: str, fetch: Callable[[], Awaitable[list[dict]]]) -> list[dict]:
    now = time.monotonic()
    hit = _catalog_cache.get(source)
    if hit is not None and now - hit[0] < _CATALOG_TTL_SECONDS:
        return hit[1]
    models = await fetch()
    _catalog_cache[source] = (now, models)
    return models


async def _gather_cloud_sources(keys: dict) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Fetch every non-local catalog source concurrently, each behind the TTL
    cache. Cache keys include the relevant API key so a key change is never
    served a stale catalog even before the explicit invalidation runs."""
    ollama_key = keys.get("ollama")
    openrouter_key = keys.get("openrouter")

    async def _ollama_cloud() -> list[dict]:
        if not ollama_key:
            return []
        return await _cached_catalog(
            f"ollama_cloud:{hash(ollama_key)}", lambda: ollama.list_cloud_models(ollama_key)
        )

    async def _openrouter() -> list[dict]:
        if not openrouter_key:
            return []
        # openrouter.list_models keeps its own TTL cache; no need to double-cache.
        return await openrouter.list_models(openrouter_key)

    async def _custom() -> list[dict]:
        return await _cached_catalog(
            f"custom:{hash(tuple(sorted((k, v or '') for k, v in keys.items())))}",
            lambda: provider_profiles.list_models(keys),
        )

    async def _remote() -> list[dict]:
        return await _cached_catalog("remote_nodes", remote_nodes.list_models)

    return await asyncio.gather(_ollama_cloud(), _openrouter(), _custom(), _remote())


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


def _enabled_lookup() -> Callable[[str, bool], bool]:
    """One settings read for the whole list instead of two per model."""
    enabled_ids = _enabled_cloud()
    disabled_ids = _disabled_cloud()

    def check(model_id: str, default: bool) -> bool:
        if model_id in enabled_ids:
            return True
        if model_id in disabled_ids:
            return False
        return default

    return check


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
        if provider == "openrouter" or model.get("gateway") or "gateway" in tags:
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
    check = _enabled_lookup()
    return [
        {
            **m,
            "enabled": check(m["id"], m.get("default_enabled", True)),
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
    ollama_cloud, openrouter_models, custom_models, _remote = await _gather_cloud_sources(keys)
    curated = [m for m in _cloud_models() if m["available"]]
    return _with_enabled(ollama_cloud + openrouter_models + custom_models + curated)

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
    keys = config.cloud_api_keys()
    local, (ollama_cloud, openrouter_models, custom_models, remote_models) = await asyncio.gather(
        ollama.list_local_models(), _gather_cloud_sources(keys)
    )
    # Any deactivated cloud model (Ollama Cloud OR a keyed provider's catalog
    # model) is hidden from the pickers — manage on the Models page.
    check = _enabled_lookup()
    cloud = [
        m
        for m in (ollama_cloud + openrouter_models + custom_models + _cloud_models())
        if check(m["id"], m.get("default_enabled", True))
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
            # Keep the model warm between turns; a cold reload costs 10s+.
            **({"keep_alive": config.OLLAMA_KEEP_ALIVE} if config.OLLAMA_KEEP_ALIVE else {}),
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
    if provider_profiles.is_custom_model_id(model_id):
        provider, _name = provider_profiles.split_model_id(model_id)
        key = config.cloud_api_keys().get(provider)
        return provider_profiles.resolve(model_id, key)
    # Cloud ids are already valid LiteLLM model strings. Pass the resolved key
    # explicitly so encrypted app-stored keys do not need to be exported.
    provider = next((m["provider"] for m in CLOUD_CATALOG if m["id"] == model_id), None)
    key = config.cloud_api_keys().get(provider or "")
    return {"model": model_id, **({"api_key": key} if key else {})}
