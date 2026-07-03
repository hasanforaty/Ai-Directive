"""Self-MoA — one model generates several candidates, then aggregates them."""

import asyncio
from typing import AsyncIterator

from .. import config, model_runtime
from .base import ChatRequest, Pattern, StreamEvent, seat_labels
from .research_common import complete_text, complete_text_guarded, stream_model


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
    """Non-streaming self-MoA used by the `self_moa_prompt` tool.

    All candidates come from the same `model_id`, so there is no distinct-model
    RAM fan-out risk here (`fanout_fits_in_memory` would trivially say "fits" —
    at most one local model is ever loaded). Each candidate still gets the
    same per-call cut-off streamed fan-out members get, so a hung/cold-loading
    call can't block the round forever.
    """
    count = _candidate_count(candidate_count)
    candidates: list[str] = []
    for index in range(1, count + 1):
        try:
            candidate = await complete_text_guarded(model_id, _candidate_messages(messages, index, count))
        except asyncio.TimeoutError:
            candidate = ""
        candidates.append(candidate)
    answer = await complete_text(model_id, _aggregate_messages(messages, candidates))
    return {"model_id": model_id, "candidate_count": count, "candidates": candidates, "answer": answer}


class SelfMoAPattern(Pattern):
    id = "self_moa"
    name = "Self-MoA"
    description = "One model samples several candidate answers, then aggregates the best final answer."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        count = _candidate_count(req.options.get("candidate_count"))
        # Candidates all come from req.model_id, so RAM fan-out fit is
        # trivially satisfied (at most one local model ever loaded) — no
        # fanout_fits_in_memory check needed here, unlike council/group/debate
        # which mix independently-chosen member models.
        seats = seat_labels([req.model_id] * count)
        candidates: list[str] = []
        try:
            for index, seat in zip(range(1, count + 1), seats):
                yield StreamEvent("status", source=seat, data={"phase": "candidate", "index": index, "count": count})
                # Run as a task (not a bare await) so an early consumer
                # disconnect (generator closed) can cancel the in-flight call
                # instead of leaving it running to completion in the background.
                task = asyncio.create_task(
                    complete_text_guarded(req.model_id, _candidate_messages(req.messages, index, count))
                )
                try:
                    candidate = await task
                except asyncio.TimeoutError:
                    yield StreamEvent("error", source=seat, text=(
                        f"{req.model_id} produced no candidate within "
                        f"{int(config.MEMBER_TIMEOUT_SECONDS)}s — continuing with the candidates received"
                    ))
                    candidate = ""
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                candidates.append(candidate)
            yield StreamEvent("status", source="aggregator", data={"phase": "aggregate", "candidate_count": count})
            async for event in stream_model(req.model_id, _aggregate_messages(req.messages, candidates), source="aggregator"):
                yield event
        except Exception as exc:
            yield StreamEvent("error", source=req.model_id, text=model_runtime.provider_error_text(req.model_id, exc))
