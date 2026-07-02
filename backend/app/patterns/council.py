"""Council / judge — the round-table anti-hallucination pattern.

N member models answer the same prompt in parallel; a judge model then reads
every answer and synthesizes the best single response (selecting, combining,
and correcting). Members stream concurrently so you watch the table fill in,
then the judge streams its verdict.

Reuses the same LiteLLM path as single_chat — this is orchestration, not new
plumbing.
"""

import asyncio
from typing import AsyncIterator

from .. import model_runtime
from .base import ChatRequest, Pattern, StreamEvent, guard_member, seat_labels

JUDGE_SYSTEM = (
    "You are the judge of a panel of AI models that each answered the same user "
    "question. You are given the original conversation and each model's answer. "
    "Produce the single best answer: prefer claims that multiple models agree on, "
    "discard anything unsupported or likely hallucinated, and combine the strongest "
    "parts. Do not mention the panel or that you are judging — just give the user the "
    "best possible answer directly."
)


async def _run_member(model_id: str, seat: str, messages: list[dict], queue: asyncio.Queue,
                      system: str | None = None) -> None:
    """Stream one member's answer into the shared queue, tagged by its seat.

    `system` is an optional persona prompt for this seat (viewpoint diversity —
    e.g. optimist vs skeptic panels); it is prepended without touching the
    shared history the other members see."""
    try:
        member_messages = ([{"role": "system", "content": system}, *messages] if system else messages)
        resp = await model_runtime.acompletion(model_id, messages=member_messages, stream=True)
        async for chunk in resp:
            usage = model_runtime.provider_usage_from_chunk(chunk)
            if usage:
                await queue.put(StreamEvent("status", source=seat, data={"phase": "provider_usage", "usage": usage}))
            if not getattr(chunk, "choices", None):
                continue
            piece = getattr(chunk.choices[0].delta, "content", None)
            if piece:
                await queue.put(StreamEvent("token", source=seat, text=piece))
        await queue.put(StreamEvent("done", source=seat))
    except Exception as exc:
        await queue.put(StreamEvent("error", source=seat, text=model_runtime.provider_error_text(model_id, exc)))


def _build_judge_messages(history: list[dict], answers: dict[str, str]) -> list[dict]:
    user_question = next(
        (m["content"] for m in reversed(history) if m["role"] == "user"), ""
    )
    panel = "\n\n".join(
        f"### Model {i + 1} ({mid})\n{text.strip() or '(no answer)'}"
        for i, (mid, text) in enumerate(answers.items())
    )
    return [
        {"role": "system", "content": JUDGE_SYSTEM},
        {
            "role": "user",
            "content": (
                f"Original question:\n{user_question}\n\n"
                f"Panel answers:\n{panel}\n\n"
                "Now give the user the single best answer."
            ),
        },
    ]


class CouncilPattern(Pattern):
    id = "council"
    name = "Council / judge"
    description = "N models answer in parallel; a judge synthesizes the best answer."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        members: list[str] = req.options.get("members") or [req.model_id]
        judge: str = req.options.get("judge") or members[0]

        yield StreamEvent("status", data={"phase": "members", "members": members, "judge": judge})

        # --- members answer (concurrently when the models fit in memory) ---
        # Seats (not raw model ids) key the answers and label the events, so
        # picking the same model twice keeps two separate streams; guard_member
        # cuts off a hung/slow member so the judge isn't blocked forever.
        # Distinct local models that can't co-reside in RAM would evict each
        # other in a swap storm, so those panels run one member at a time.
        seats = seat_labels(members)
        member_systems: dict[str, str] = req.options.get("member_systems") or {}
        queue: asyncio.Queue = asyncio.Queue()
        answers: dict[str, str] = {seat: "" for seat in seats}
        pairs = list(zip(members, seats))
        concurrent = await model_runtime.fanout_fits_in_memory(members)
        if not concurrent:
            yield StreamEvent("status", data={
                "phase": "members_sequential",
                "reason": "these local models do not fit in memory together — running one at a time",
            })
        indexed = list(enumerate(pairs))
        waves = [indexed] if concurrent else [[entry] for entry in indexed]

        for wave in waves:
            tasks = [
                asyncio.create_task(guard_member(
                    _run_member(m, seat, req.messages, queue,
                                system=member_systems.get(str(index))),
                    m, seat, queue))
                for index, (m, seat) in wave
            ]
            finished = 0
            try:
                while finished < len(wave):
                    ev = await queue.get()
                    if ev.type == "token":
                        answers[ev.source] += ev.text
                    elif ev.type in ("done", "error"):
                        finished += 1
                    yield ev
            finally:
                # If the consumer stops early (client disconnect closes this
                # generator), cancel still-running members so they stop generating.
                for t in tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        # --- judge synthesizes ---
        yield StreamEvent("status", source="judge", data={"phase": "judge"})
        try:
            resp = await model_runtime.acompletion(judge, messages=_build_judge_messages(req.messages, answers), stream=True)
            async for chunk in resp:
                usage = model_runtime.provider_usage_from_chunk(chunk)
                if usage:
                    yield StreamEvent("status", source="judge", data={"phase": "provider_usage", "usage": usage})
                if not getattr(chunk, "choices", None):
                    continue
                piece = getattr(chunk.choices[0].delta, "content", None)
                if piece:
                    yield StreamEvent("token", source="judge", text=piece)
            yield StreamEvent("done", source="judge")
        except Exception as exc:
            yield StreamEvent("error", source="judge", text=model_runtime.provider_error_text(judge, exc))
