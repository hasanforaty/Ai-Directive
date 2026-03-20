"""The model hub: the single source of truth for "what can I chat with?"

A model entry the UI sees:
    {id, label, provider, type: local|cloud, available, chat}

`chat` is False for embedding-only local models (e.g. nomic-embed-text), which
can't do chat completions. Chat/council/group/agent selectors and the workflow
planner skip non-chat models; RAG still uses them via config.RAG_EMBED_MODEL.

resolve(model_id) turns our stable id into the keyword args LiteLLM needs,
so the rest of the app never has to know provider-specific details.
"""

from . import config
from .providers import ollama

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
    """All models, local first. Includes unavailable cloud ones (greyed out in UI)."""
    local = await ollama.list_local_models()
    return local + _cloud_models()


def resolve(model_id: str) -> dict:
    """Map a model id to LiteLLM acompletion kwargs."""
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
