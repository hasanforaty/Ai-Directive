"""Shared helpers for research-backed orchestration patterns."""

from typing import AsyncIterator

from .. import model_runtime
from .base import StreamEvent


async def stream_model(model_id: str, messages: list[dict], *, source: str | None = None) -> AsyncIterator[StreamEvent]:
    """Stream one model call as Pattern events."""
    source_id = source or model_id
    try:
        response = await model_runtime.acompletion(model_id, messages=messages, stream=True)
        async for chunk in response:
            usage = model_runtime.provider_usage_from_chunk(chunk)
            if usage:
                yield StreamEvent(type="status", source=source_id, data={"phase": "provider_usage", "usage": usage})
            if not getattr(chunk, "choices", None):
                continue
            delta = chunk.choices[0].delta
            piece = getattr(delta, "content", None)
            if piece:
                yield StreamEvent(type="token", source=source_id, text=piece)
        yield StreamEvent(type="done", source=source_id)
    except Exception as exc:
        yield StreamEvent(
            type="error",
            source=source_id,
            text=model_runtime.provider_error_text(model_id, exc),
            data={"model_id": model_id},
        )


async def complete_text(model_id: str, messages: list[dict]) -> str:
    """Collect one non-streaming model response as text."""
    response = await model_runtime.acompletion(model_id, messages=messages, stream=False)
    if not getattr(response, "choices", None):
        return ""
    message = getattr(response.choices[0], "message", None)
    return str(getattr(message, "content", None) or "")
