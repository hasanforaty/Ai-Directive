"""Group chat — several AIs discuss with you and each other.

Unlike the council (parallel answers + a judge), here the AIs take turns in one
shared thread: each participant sees the running conversation, including what the
other AIs just said this round, and adds its own reply. No judge — it's a
discussion.
"""

from typing import AsyncIterator

import litellm

from .. import context, registry
from .base import ChatRequest, Pattern, StreamEvent

GROUP_SYSTEM = (
    "You are {name}, one of several AI models in a group discussion with a human "
    "(User) and other AIs ({others}). Read the conversation and add a single, "
    "concise reply as yourself. You may agree, disagree, or build on what others "
    "said, and you can address them by name. Reply ONLY as {name} — do not write "
    "other participants' messages, and do not prefix your reply with your name."
)


def short_name(model_id: str) -> str:
    return model_id.split("/")[-1].split(":")[0]


class GroupChatPattern(Pattern):
    id = "group_chat"
    name = "Group chat"
    description = "Several AIs discuss with you and each other in one thread."

    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        participants: list[str] = req.options.get("participants") or [req.model_id]
        transcript: list[dict] = list(req.options.get("transcript") or [])
        names = [short_name(p) for p in participants]

        # Each participant replies in turn, seeing the prior replies this round.
        for pid in participants:
            me = short_name(pid)
            others = ", ".join(n for n in names if n != me) or "no other AIs yet"

            # Trim the transcript to roughly fit this model's window.
            budget_chars = max(2000, (context.context_window(pid) - 1200) * 3)
            kept: list[dict] = []
            used = 0
            for e in reversed(transcript):
                line = f"{e['speaker']}: {e['content']}"
                if kept and used + len(line) > budget_chars:
                    break
                kept.insert(0, e)
                used += len(line)
            convo = "\n".join(f"{e['speaker']}: {e['content']}" for e in kept)

            messages = [
                {"role": "system", "content": GROUP_SYSTEM.format(name=me, others=others)},
                {"role": "user", "content": f"Conversation so far:\n{convo}\n\nReply as {me}:"},
            ]
            reply = ""
            try:
                resp = await litellm.acompletion(messages=messages, stream=True, **registry.resolve(pid))
                async for chunk in resp:
                    piece = getattr(chunk.choices[0].delta, "content", None)
                    if piece:
                        reply += piece
                        yield StreamEvent("token", source=pid, text=piece)
                yield StreamEvent("done", source=pid)
            except Exception as exc:
                yield StreamEvent("error", source=pid, text=str(exc))

            transcript.append({"speaker": me, "content": reply})
