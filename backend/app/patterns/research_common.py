"""Shared helpers for research-backed orchestration patterns."""

import asyncio
from typing import AsyncIterator

from .. import config, model_runtime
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


async def complete_text_guarded(model_id: str, messages: list[dict]) -> str:
    """`complete_text` with the same per-call cut-off `guard_member` gives
    streamed fan-out members (`config.MEMBER_TIMEOUT_SECONDS`, 0 disables).

    For callers that collect one-shot (non-streaming) completions serially —
    e.g. self-MoA candidates from a single model — so a hung/cold-loading call
    can't block the whole round forever. Raises `asyncio.TimeoutError` on
    expiry; the caller decides how to surface that as a pattern event.
    """
    timeout = config.MEMBER_TIMEOUT_SECONDS
    return await asyncio.wait_for(complete_text(model_id, messages), timeout or None)
