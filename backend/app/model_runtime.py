"""Model-call runtime for local/cloud LiteLLM models and AI Directive nodes."""

import os
from dataclasses import dataclass
from typing import AsyncIterator

import litellm

from . import registry, remote_nodes
from .providers import ollama


@dataclass
class _Delta:
    content: str | None = None


@dataclass
class _Message:
    content: str | None = None


@dataclass
class _Choice:
    delta: _Delta | None = None
    message: _Message | None = None


@dataclass
class _Chunk:
    choices: list[_Choice]
    usage: dict | None = None


@dataclass
class _Response:
    choices: list[_Choice]


async def _remote_stream(model_id: str, messages: list[dict]) -> AsyncIterator[_Chunk]:
    async for event in remote_nodes.stream_completion(model_id, messages):
        etype = event.get("type")
        if etype == "token":
            yield _Chunk(choices=[_Choice(delta=_Delta(content=str(event.get("text") or "")))])
        elif etype == "error":
            raise remote_nodes.RemoteNodeError(str(event.get("text") or "remote node completion failed"))


async def acompletion(model_id: str, *, messages: list[dict], stream: bool = False, **kwargs):
    """`litellm.acompletion` shape, with remote-node ids routed over node SSE."""
    if remote_nodes.is_remote_model_id(model_id):
        if stream:
            return _remote_stream(model_id, messages)
        text = await remote_nodes.complete_text(model_id, messages)
        return _Response(choices=[_Choice(message=_Message(content=text))])

    if stream and "stream_options" not in kwargs:
        kwargs["stream_options"] = {"include_usage": True}
    return await litellm.acompletion(messages=messages, stream=stream, **kwargs, **registry.resolve(model_id))


# Loading a model costs roughly its file size plus KV-cache/runtime overhead;
# leave the OS and the app real headroom. Deliberately rough — the goal is to
# catch the clearly-impossible case (two 5-9 GB models on a 16 GB machine)
# before it becomes a swap storm, not to model Ollama's scheduler precisely.
_FANOUT_OVERHEAD = 1.25
_FANOUT_RAM_BUDGET = 0.7


def _host_ram_bytes() -> int:
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        return 0


async def fanout_fits_in_memory(model_ids: list[str]) -> bool:
    """Can these models answer **concurrently** on this machine?

    Only distinct local Ollama models compete for RAM (cloud/remote models cost
    nothing locally; duplicate ids share one loaded copy). Unknown sizes or any
    lookup failure fail open — a wrong 'sequential' would silently slow down
    setups that are actually fine.
    """
    local = sorted({m[len("ollama/"):] for m in model_ids if m.startswith("ollama/")})
    if len(local) <= 1:
        return True
    ram = _host_ram_bytes()
    if ram <= 0:
        return True
    try:
        sizes = await ollama.installed()
    except Exception:
        return True
    total = 0
    for name in local:
        size = (sizes.get(name) or {}).get("size_bytes") or 0
        if size <= 0:
            return True
        total += size
    return total * _FANOUT_OVERHEAD <= ram * _FANOUT_RAM_BUDGET


def _usage_value(usage, key: str) -> int | None:
    if usage is None:
        return None
    if isinstance(usage, dict):
        value = usage.get(key)
    else:
        value = getattr(usage, key, None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def provider_usage_from_chunk(chunk) -> dict | None:
    """Normalize provider/LiteLLM stream usage chunks.

    OpenAI-compatible streams can include a final chunk with usage when
    `stream_options.include_usage` is set. Local/remote routes often omit it, so
    callers must keep estimates as fallback.
    """
    usage = getattr(chunk, "usage", None)
    if usage is None and isinstance(chunk, dict):
        usage = chunk.get("usage")
    prompt = _usage_value(usage, "prompt_tokens")
    completion = _usage_value(usage, "completion_tokens")
    total = _usage_value(usage, "total_tokens")
    if prompt is None and completion is None and total is None:
        return None
    if total is None and (prompt is not None or completion is not None):
        total = (prompt or 0) + (completion or 0)
    return {
        "input_tokens": prompt,
        "output_tokens": completion,
        "total_tokens": total,
        "source": "provider",
    }


def _provider_label(model_id: str) -> str:
    if model_id.startswith("ollama/"):
        return "the local Ollama server"
    if model_id.startswith("ollamacloud/"):
        return "Ollama Cloud"
    if model_id.startswith("openrouter/"):
        return "OpenRouter"
    if model_id.startswith("custom/"):
        parts = model_id.split("/")
        return parts[1] if len(parts) > 2 else "the custom provider"
    if model_id.startswith("anthropic/"):
        return "Anthropic"
    if model_id.startswith("gemini/"):
        return "Gemini"
    if model_id.startswith(("gpt-", "o1", "o3", "o4")):
        return "OpenAI"
    return "the provider"


def provider_error_text(model_id: str, exc: Exception) -> str:
    """Human-facing provider failure text for chat streams.

    Keep the original provider message when we do not recognize it, but translate
    common gateway/auth failures into something actionable for the user. The raw
    detail is appended (truncated) so nothing is lost for debugging.
    """
    raw = str(exc) or exc.__class__.__name__
    lowered = raw.lower()
    provider = _provider_label(model_id)
    detail = raw if len(raw) <= 200 else raw[:200] + "…"

    friendly = None
    if any(marker in lowered for marker in (
        "missing credentials", "api key", "api_key", "authenticationerror",
        "unauthorized", "invalid_api_key", "401",
    )):
        friendly = (f"{provider} rejected the request: no valid API key. "
                    "Add or update the key in Settings → Cloud API keys, then retry.")
    elif any(marker in lowered for marker in ("rate limit", "ratelimit", "429", "quota")):
        friendly = (f"{provider} rate limit or quota hit for '{model_id}'. "
                    "Wait a moment and retry, or check your plan/billing.")
    elif any(marker in lowered for marker in ("not found", "notfounderror", "does not exist", "no such model")):
        friendly = (f"Model '{model_id}' isn't available from {provider} — it may "
                    "not be installed/pulled, or the id is wrong. Check the Models page.")
    elif any(marker in lowered for marker in ("connection", "connect", "timed out", "timeout", "unreachable")):
        if model_id.startswith("ollama/"):
            friendly = ("Can't reach the local Ollama server — is it running? "
                        "Check the Ollama host in Settings.")
        else:
            friendly = f"Can't reach {provider} — network problem or the service is down. Retry in a moment."

    if friendly is None:
        return raw
    return f"{friendly} ({detail})"
