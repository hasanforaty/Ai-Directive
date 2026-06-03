"""Self-Refine — draft, critique, then revise with the selected model."""

from typing import AsyncIterator

from .base import ChatRequest, Pattern, StreamEvent
from .research_common import complete_text, stream_model


DRAFT_SYSTEM = (
    "Draft a direct answer to the user's request. Focus on correctness and do "
    "not include hidden reasoning."
)

CRITIQUE_SYSTEM = (
    "Review the draft answer for correctness, missing constraints, ambiguity, "
    "and unnecessary verbosity. Return a concise critique with concrete fixes."
)

REVISE_SYSTEM = (
    "Revise the draft using the critique. Answer the user directly. Do not "
    "include the critique or mention the refinement process."
)


def _latest_user(messages: list[dict]) -> str:
    return str(next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), ""))


async def run_self_refine(model_id: str, messages: list[dict]) -> dict:
    question = _latest_user(messages)
    draft = await complete_text(model_id, [{"role": "system", "content": DRAFT_SYSTEM}, *messages])
    critique = await complete_text(model_id, [
        {"role": "system", "content": CRITIQUE_SYSTEM},
        {"role": "user", "content": f"User request:\n{question}\n\nDraft answer:\n{draft}"},
    ])
    final_messages = [
        {"role": "system", "content": REVISE_SYSTEM},
        {"role": "user", "content": f"User request:\n{question}\n\nDraft answer:\n{draft}\n\nCritique:\n{critique}"},
    ]
    answer = await complete_text(model_id, final_messages)
    return {"draft": draft, "critique": critique, "answer": answer}


def build_revise_messages(messages: list[dict], draft: str, critique: str) -> list[dict]:
    question = _latest_user(messages)
    return [
        {"role": "system", "content": REVISE_SYSTEM},
        {"role": "user", "content": f"User request:\n{question}\n\nDraft answer:\n{draft}\n\nCritique:\n{critique}"},
    ]


class SelfRefinePattern(Pattern):
    id = "self_refine"
    name = "Self-Refine"
    description = "Draft, critique, and revise with the selected model."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        try:
            yield StreamEvent("status", source=req.model_id, data={"phase": "draft"})
            draft = await complete_text(req.model_id, [{"role": "system", "content": DRAFT_SYSTEM}, *req.messages])
            yield StreamEvent("status", source=req.model_id, data={"phase": "critique", "draft": draft})
            critique = await complete_text(req.model_id, [
                {"role": "system", "content": CRITIQUE_SYSTEM},
                {"role": "user", "content": f"User request:\n{_latest_user(req.messages)}\n\nDraft answer:\n{draft}"},
            ])
            yield StreamEvent("status", source=req.model_id, data={"phase": "revise", "critique": critique})
            async for event in stream_model(req.model_id, build_revise_messages(req.messages, draft, critique)):
                yield event
        except Exception as exc:
            from .. import model_runtime
            yield StreamEvent("error", source=req.model_id, text=model_runtime.provider_error_text(req.model_id, exc))
