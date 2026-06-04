"""Multi-Agent Debate — answers, cross-critiques, then a judge verdict."""

import asyncio
from typing import AsyncIterator

from .base import ChatRequest, Pattern, StreamEvent
from .research_common import complete_text, stream_model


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


async def _collect_stream(model_id: str, messages: list[dict], queue: asyncio.Queue) -> None:
    async for event in stream_model(model_id, messages):
        await queue.put(event)


def _latest_user(messages: list[dict]) -> str:
    return str(next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), ""))


def _panel_text(answers: dict[str, str]) -> str:
    return "\n\n".join(f"### {model_id}\n{answer.strip() or '(no answer)'}" for model_id, answer in answers.items())


def _critique_messages(question: str, answers: dict[str, str], critic: str) -> list[dict]:
    return [
        {"role": "system", "content": CRITIQUE_SYSTEM},
        {
            "role": "user",
            "content": (
                f"Original request:\n{question}\n\n"
                f"Your model id: {critic}\n\n"
                f"Initial answers:\n{_panel_text(answers)}\n\n"
                "Critique the panel."
            ),
        },
    ]


def _judge_messages(question: str, answers: dict[str, str], critiques: dict[str, str]) -> list[dict]:
    critique_text = "\n\n".join(f"### {model_id}\n{critique.strip() or '(no critique)'}" for model_id, critique in critiques.items())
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


async def run_debate(model_id: str, prompt: str, members: list[str], judge: str | None = None) -> dict:
    question_messages = [{"role": "user", "content": prompt}]
    selected_members = members or [model_id]
    judge_id = judge or selected_members[0]
    answers = {
        member: await complete_text(member, question_messages)
        for member in selected_members
    }
    critiques = {
        member: await complete_text(member, _critique_messages(prompt, answers, member))
        for member in selected_members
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
        queue: asyncio.Queue = asyncio.Queue()
        answers: dict[str, str] = {member: "" for member in members}
        tasks = [asyncio.create_task(_collect_stream(member, req.messages, queue)) for member in members]

        finished = 0
        while finished < len(members):
            event = await queue.get()
            if event.type == "token":
                answers[event.source] += event.text
            elif event.type in ("done", "error"):
                finished += 1
            yield event
        await asyncio.gather(*tasks, return_exceptions=True)

        yield StreamEvent("status", source="debate", data={"phase": "debate_critiques"})
        critiques: dict[str, str] = {}
        for member in members:
            critique = await complete_text(member, _critique_messages(question, answers, member))
            critiques[member] = critique
            yield StreamEvent("status", source=member, data={"phase": "critique", "critique": critique})

        yield StreamEvent("status", source="judge", data={"phase": "judge"})
        async for event in stream_model(judge, _judge_messages(question, answers, critiques), source="judge"):
            yield event
