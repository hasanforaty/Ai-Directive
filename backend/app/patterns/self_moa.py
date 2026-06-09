"""Self-MoA — one model generates several candidates, then aggregates them."""

from typing import AsyncIterator

from .base import ChatRequest, Pattern, StreamEvent
from .research_common import complete_text, stream_model


CANDIDATE_SYSTEM = (
    "Generate one independent candidate answer to the user's request. Focus on "
    "correctness, useful constraints, and directness. Do not mention other "
    "candidates or hidden reasoning."
)

AGGREGATOR_SYSTEM = (
    "You are aggregating several independent candidate answers from the same "
    "model. Produce the best direct answer for the user by preserving correct "
    "points, fixing mistakes, removing duplication, and calling out uncertainty "
    "when needed. Do not mention the aggregation process unless asked."
)


def _latest_user(messages: list[dict]) -> str:
    return str(next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), ""))


def _candidate_count(raw: object) -> int:
    try:
        count = int(raw or 3)
    except (TypeError, ValueError):
        count = 3
    return max(2, min(6, count))


def _candidate_messages(messages: list[dict], index: int, count: int) -> list[dict]:
    return [
        {"role": "system", "content": CANDIDATE_SYSTEM},
        *messages,
        {
            "role": "user",
            "content": (
                f"Candidate {index} of {count}: answer independently. "
                "Use a distinct angle if it improves the result."
            ),
        },
    ]


def _aggregate_messages(messages: list[dict], candidates: list[str]) -> list[dict]:
    question = _latest_user(messages)
    candidate_block = "\n\n".join(
        f"### Candidate {index}\n{candidate.strip() or '(empty)'}"
        for index, candidate in enumerate(candidates, start=1)
    )
    return [
        {"role": "system", "content": AGGREGATOR_SYSTEM},
        {
            "role": "user",
            "content": (
                f"Original request:\n{question}\n\n"
                f"Candidate answers:\n{candidate_block}\n\n"
                "Now produce the best final answer."
            ),
        },
    ]


async def run_self_moa(model_id: str, messages: list[dict], candidate_count: int = 3) -> dict:
    count = _candidate_count(candidate_count)
    candidates = [
        await complete_text(model_id, _candidate_messages(messages, index, count))
        for index in range(1, count + 1)
    ]
    answer = await complete_text(model_id, _aggregate_messages(messages, candidates))
    return {"model_id": model_id, "candidate_count": count, "candidates": candidates, "answer": answer}


class SelfMoAPattern(Pattern):
    id = "self_moa"
    name = "Self-MoA"
    description = "One model samples several candidate answers, then aggregates the best final answer."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        count = _candidate_count(req.options.get("candidate_count"))
        try:
            candidates: list[str] = []
            for index in range(1, count + 1):
                yield StreamEvent("status", source=req.model_id, data={"phase": "candidate", "index": index, "count": count})
                candidate = await complete_text(req.model_id, _candidate_messages(req.messages, index, count))
                candidates.append(candidate)
            yield StreamEvent("status", source="aggregator", data={"phase": "aggregate", "candidate_count": count})
            async for event in stream_model(req.model_id, _aggregate_messages(req.messages, candidates), source="aggregator"):
                yield event
        except Exception as exc:
            from .. import model_runtime
            yield StreamEvent("error", source=req.model_id, text=model_runtime.provider_error_text(req.model_id, exc))
