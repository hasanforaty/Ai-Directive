"""Group chat — several AIs discuss with you and each other.

Each user turn creates a room round. All participants answer in parallel from
the same transcript snapshot: earlier user/model turns plus the latest user
message. Same-round replies are not visible to other participants until the
round is persisted and used as memory on the next user turn.
"""

import asyncio
from typing import AsyncIterator

from .. import context, model_runtime
from .base import ChatRequest, Pattern, StreamEvent, guard_member, seat_labels

GROUP_SYSTEM = (
    "You are {name}, taking part in a group chat with a human (User) and other AIs "
    "({others}). Behave like a participant in a real discussion. You can refer to "
    "what other AIs said in earlier rounds, but you cannot see their answers to "
    "the user's latest message yet. Give your own concise response to the latest "
    "message. Reply ONLY as {name}: never speak for anyone else and don't prefix "
    "your message with your own name."
)


def short_name(model_id: str) -> str:
    return model_id.split("/")[-1].split(":")[0]


def _trim(history: list[dict], budget_chars: int) -> str:
    kept: list[dict] = []
    used = 0
    for e in reversed(history):
        line = f"{e['speaker']}: {e['content']}"
        if kept and used + len(line) > budget_chars:
            break
        kept.insert(0, e)
        used += len(line)
    return "\n".join(f"{e['speaker']}: {e['content']}" for e in kept)


class GroupChatPattern(Pattern):
    id = "group_chat"
    name = "Group chat"
    description = "Several AIs discuss with you and each other in one thread."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        participants: list[str] = req.options.get("participants") or [req.model_id]
        history: list[dict] = req.options.get("transcript") or []  # up to the user's new msg
        names = [short_name(p) for p in participants]

        yield StreamEvent("status", data={"phase": "participants", "participants": participants})

        # Seats key answers/events so a duplicated participant keeps two
        # separate streams; guard_member stops one hung model blocking the round.
        seats = seat_labels(participants)
        queue: asyncio.Queue[StreamEvent] = asyncio.Queue()
        answers: dict[str, str] = {seat: "" for seat in seats}

        async def run_participant(pid: str, seat: str) -> None:
            me = short_name(pid)
            others = ", ".join(n for n in names if n != me) or "no other AIs"
            convo = _trim(history, max(2000, (context.context_window(pid) - 1200) * 3))
            messages = [
                {"role": "system", "content": GROUP_SYSTEM.format(name=me, others=others)},
                {"role": "user", "content": f"Conversation so far:\n{convo}\n\nReply to the latest message as {me}:"},
            ]
            try:
                resp = await model_runtime.acompletion(pid, messages=messages, stream=True)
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
                await queue.put(StreamEvent("error", source=seat, text=model_runtime.provider_error_text(pid, exc)))

        # Distinct local models that can't co-reside in RAM would evict each
        # other in a swap storm, so those rounds run one participant at a time.
        pairs = list(zip(participants, seats))
        concurrent = await model_runtime.fanout_fits_in_memory(participants)
        if not concurrent:
            yield StreamEvent("status", data={
                "phase": "members_sequential",
                "reason": "these local models do not fit in memory together — running one at a time",
            })
        waves = [pairs] if concurrent else [[pair] for pair in pairs]

        for wave in waves:
            tasks = [
                asyncio.create_task(guard_member(run_participant(pid, seat), pid, seat, queue))
                for pid, seat in wave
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
                # generator), cancel still-running participants so they stop.
                for t in tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
