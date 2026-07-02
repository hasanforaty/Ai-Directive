"""Single-model streaming chat — the Phase 1 pattern and the base everything reuses."""

from typing import AsyncIterator

import litellm

from .. import model_runtime
from .base import ChatRequest, Pattern, StreamEvent

# Keep LiteLLM quiet and predictable for a local app.
litellm.drop_params = True  # ignore params a given provider doesn't support
litellm.suppress_debug_info = True


class SingleChatPattern(Pattern):
    id = "single_chat"
    name = "Single chat"
    description = "Stream a reply from one selected model."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        try:
            temperature = req.options.get("temperature")
            response = await model_runtime.acompletion(
                req.model_id,
                messages=req.messages,
                stream=True,
                **({"temperature": float(temperature)} if temperature is not None else {}),
            )
            async for chunk in response:
                usage = model_runtime.provider_usage_from_chunk(chunk)
                if usage:
                    yield StreamEvent(type="status", source=req.model_id, data={"phase": "provider_usage", "usage": usage})
                if not getattr(chunk, "choices", None):
                    continue
                delta = chunk.choices[0].delta
                piece = getattr(delta, "content", None)
                if piece:
                    yield StreamEvent(type="token", source=req.model_id, text=piece)
            yield StreamEvent(type="done", source=req.model_id)
        except Exception as exc:  # surface provider/network errors to the UI
            yield StreamEvent(
                type="error",
                source=req.model_id,
                text=model_runtime.provider_error_text(req.model_id, exc),
                data={"model_id": req.model_id},
            )
