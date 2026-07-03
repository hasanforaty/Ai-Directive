"""Multi-Agent Debate — answers, cross-critiques, then a judge verdict."""

import asyncio
from typing import AsyncIterator

from .. import config, model_runtime
from .base import ChatRequest, Pattern, StreamEvent, guard_member, seat_labels
from .research_common import complete_text, complete_text_guarded, stream_model


CRITIQUE_SYSTEM = (
    "You are in a multi-agent debate. Review the other answers for mistakes, "
    "missing constraints, and unsupported claims. Keep the critique concise and "
    "focused on what should change in the final answer."
)

JUDGE_SYSTEM = (
    "You are judging a multi-agent debate. Use the original request, initial "
    "answers, and critiques to produce the best direct answer for the user. "
    "Prefer well-supported claims, call out uncertainty when needed, and do not "
    "mention the debate process unless the user asks."
)


async def _run_member(model_id: str, seat: str, messages: list[dict], queue: asyncio.Queue) -> None:
    """Stream one member's initial answer into the shared queue, tagged by seat."""
    async for event in stream_model(model_id, messages, source=seat):
        await queue.put(event)


def _latest_user(messages: list[dict]) -> str:
    return str(next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), ""))


def _panel_text(answers: dict[str, str]) -> str:
    return "\n\n".join(f"### {seat}\n{answer.strip() or '(no answer)'}" for seat, answer in answers.items())


def _critique_messages(question: str, answers: dict[str, str], critic_seat: str) -> list[dict]:
    return [
        {"role": "system", "content": CRITIQUE_SYSTEM},
        {
            "role": "user",
            "content": (
                f"Original request:\n{question}\n\n"
                f"Your seat: {critic_seat}\n\n"
                f"Initial answers:\n{_panel_text(answers)}\n\n"
                "Critique the panel."
            ),
        },
    ]


def _judge_messages(question: str, answers: dict[str, str], critiques: dict[str, str]) -> list[dict]:
    critique_text = "\n\n".join(f"### {seat}\n{critique.strip() or '(no critique)'}" for seat, critique in critiques.items())
    return [
        {"role": "system", "content": JUDGE_SYSTEM},
        {
            "role": "user",
            "content": (
                f"Original request:\n{question}\n\n"
                f"Initial answers:\n{_panel_text(answers)}\n\n"
                f"Critiques:\n{critique_text}\n\n"
                "Now give the user the final answer."
            ),
        },
    ]


async def _complete_or_empty(model_id: str, messages: list[dict]) -> str:
    """One guarded member call for the tool path: '' on timeout, keep going."""
    try:
        return await complete_text_guarded(model_id, messages)
    except asyncio.TimeoutError:
        return ""


async def run_debate(model_id: str, prompt: str, members: list[str], judge: str | None = None) -> dict:
    """Non-streaming debate used by the `multi_agent_debate` tool.

    Calls happen one at a time (no concurrent model loads), so there is no RAM
    fan-out risk here — but seats still key answers/critiques so a duplicated
    member id does not collapse into a single dict entry, and every member call
    gets the same per-call cut-off as the streaming phases so one hung model
    can't wedge the workflow/tool path (a timed-out call records ''; the judge
    stays unguarded, matching council).
    """
    question_messages = [{"role": "user", "content": prompt}]
    selected_members = members or [model_id]
    judge_id = judge or selected_members[0]
    seats = seat_labels(selected_members)
    pairs = list(zip(selected_members, seats))
    answers = {
        seat: await _complete_or_empty(member, question_messages)
        for member, seat in pairs
    }
    critiques = {
        seat: await _complete_or_empty(member, _critique_messages(prompt, answers, seat))
        for member, seat in pairs
    }
    verdict = await complete_text(judge_id, _judge_messages(prompt, answers, critiques))
    return {"members": selected_members, "judge": judge_id, "answers": answers, "critiques": critiques, "answer": verdict}


class DebatePattern(Pattern):
    id = "debate"
    name = "Multi-Agent Debate"
    description = "Members answer, critique each other, then a judge gives the verdict."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        members: list[str] = req.options.get("members") or [req.model_id]
        judge: str = req.options.get("judge") or members[0]
        question = _latest_user(req.messages)

        yield StreamEvent("status", data={"phase": "debate_answers", "members": members, "judge": judge})

        # Seats (not raw model ids) key the answers so a duplicated member
        # keeps its own stream and its own critique/judge entry; guard_member
        # cuts off a hung/slow member so the round isn't blocked forever.
        # Distinct local models that can't co-reside in RAM would evict each
        # other in a swap storm, so those panels run one member at a time.
        seats = seat_labels(members)
        pairs = list(zip(members, seats))
        queue: asyncio.Queue = asyncio.Queue()
        answers: dict[str, str] = {seat: "" for seat in seats}
        concurrent = await model_runtime.fanout_fits_in_memory(members)
        if not concurrent:
            yield StreamEvent("status", data={
                "phase": "members_sequential",
                "reason": "these local models do not fit in memory together — running one at a time",
            })
        waves = [pairs] if concurrent else [[pair] for pair in pairs]

        for wave in waves:
            tasks = [
                asyncio.create_task(guard_member(
                    _run_member(member, seat, req.messages, queue), member, seat, queue))
                for member, seat in wave
            ]
            finished = 0
            try:
                while finished < len(wave):
                    event = await queue.get()
                    if event.type == "token":
                        answers[event.source] += event.text
                    elif event.type in ("done", "error"):
                        finished += 1
                    yield event
            finally:
                # If the consumer stops early (client disconnect closes this
                # generator), cancel still-running members so they stop generating.
                for t in tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        yield StreamEvent("status", source="debate", data={"phase": "debate_critiques"})
        critiques: dict[str, str] = {}
        for member, seat in pairs:
            # Same per-call cut-off the answer phase gets: a member that hangs
            # while critiquing must not block the debate forever — record an
            # empty critique ("(no critique)" in the judge panel) and move on.
            try:
                critique = await complete_text_guarded(member, _critique_messages(question, answers, seat))
            except asyncio.TimeoutError:
                yield StreamEvent("error", source=seat, text=(
                    f"{member} produced no critique within {int(config.MEMBER_TIMEOUT_SECONDS)}s "
                    "— continuing with the critiques received"
                ))
                critique = ""
            critiques[seat] = critique
            yield StreamEvent("status", source=seat, data={"phase": "critique", "critique": critique})

        yield StreamEvent("status", source="judge", data={"phase": "judge"})
        async for event in stream_model(judge, _judge_messages(question, answers, critiques), source="judge"):
            yield event
