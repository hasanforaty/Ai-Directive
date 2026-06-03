"""Solo Performance Prompting — one model simulates a small internal panel."""

from typing import AsyncIterator

from .base import ChatRequest, Pattern, StreamEvent
from .research_common import complete_text, stream_model


SOLO_SYSTEM = (
    "You are using Solo Performance Prompting. Internally simulate a compact "
    "panel of three perspectives: planner, skeptic, and domain expert. Use the "
    "panel to find gaps and stronger reasoning, then answer the user directly. "
    "Do not reveal hidden deliberation, do not claim multiple real models were "
    "called, and keep the final answer concise unless the user asks for detail."
)


def build_solo_messages(messages: list[dict]) -> list[dict]:
    return [{"role": "system", "content": SOLO_SYSTEM}, *messages]


async def run_solo_performance(model_id: str, messages: list[dict]) -> str:
    return await complete_text(model_id, build_solo_messages(messages))


class SoloPerformancePattern(Pattern):
    id = "solo_performance"
    name = "Solo Performance"
    description = "One model simulates a compact inner panel before answering."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        yield StreamEvent("status", source=req.model_id, data={"phase": "solo_performance"})
        async for event in stream_model(req.model_id, build_solo_messages(req.messages)):
            yield event
