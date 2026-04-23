"""Model-call runtime for local/cloud LiteLLM models and AI Directive nodes."""

from dataclasses import dataclass
from typing import AsyncIterator

import litellm

from . import registry, remote_nodes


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


def provider_error_text(model_id: str, exc: Exception) -> str:
    """Human-facing provider failure text for chat streams.

    Keep the original provider message when we do not recognize it, but translate
    common gateway/auth failures into something actionable for the user.
    """
    raw = str(exc)
    lowered = raw.lower()
    if model_id.startswith("agentrouter/") and "unauthorized_client" in lowered:
        return (
            "AgentRouter rejected this app/client before the model call. "
            "The token is present, but AgentRouter returned unauthorized_client_error; "
            "use OpenRouter or a direct provider route for now, or contact AgentRouter support to allow this client."
        )
    return raw
