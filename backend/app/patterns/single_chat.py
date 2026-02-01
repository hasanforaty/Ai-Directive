"""Single-model streaming chat — the Phase 1 pattern and the base everything reuses."""

from typing import AsyncIterator

import litellm

from .. import registry
from .base import ChatRequest, Pattern, StreamEvent

# Keep LiteLLM quiet and predictable for a local app.
litellm.drop_params = True  # ignore params a given provider doesn't support
litellm.suppress_debug_info = True


class SingleChatPattern(Pattern):
    id = "single_chat"
    name = "Single chat"
    description = "Stream a reply from one selected model."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        params = registry.resolve(req.model_id)
        try:
            response = await litellm.acompletion(
                messages=req.messages,
                stream=True,
                **params,
            )
            async for chunk in response:
                delta = chunk.choices[0].delta
                piece = getattr(delta, "content", None)
                if piece:
                    yield StreamEvent(type="token", source=req.model_id, text=piece)
            yield StreamEvent(type="done", source=req.model_id)
        except Exception as exc:  # surface provider/network errors to the UI
            yield StreamEvent(
                type="error",
                source=req.model_id,
                text=str(exc),
                data={"model_id": req.model_id},
            )
