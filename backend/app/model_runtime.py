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

    return await litellm.acompletion(messages=messages, stream=stream, **kwargs, **registry.resolve(model_id))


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
