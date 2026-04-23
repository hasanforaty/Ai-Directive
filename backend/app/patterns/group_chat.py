"""Group chat — several AIs discuss with you and each other.

Unlike the council (parallel answers + a judge), the AIs take turns in one
shared thread. Each one sees the conversation AND, crucially, exactly what the
other AIs said *this round* — and is told to respond to them by name, so it's a
real discussion rather than parallel monologues.
"""

from typing import AsyncIterator

from .. import context, model_runtime
from .base import ChatRequest, Pattern, StreamEvent

GROUP_SYSTEM = (
    "You are {name}, taking part in a group chat with a human (User) and other AIs "
    "({others}). Behave like a participant in a real discussion: when other AIs have "
    "already responded this round, engage with them directly — name them and say "
    "whether you agree, disagree, or want to add something — and only then give your "
    "own take. Keep it concise and conversational. Reply ONLY as {name}: never speak "
    "for anyone else and don't prefix your message with your own name."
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

        round_replies: list[tuple[str, str]] = []  # what AIs said THIS round
        for pid in participants:
            me = short_name(pid)
            others = ", ".join(n for n in names if n != me) or "no other AIs"
            convo = _trim(history, max(2000, (context.context_window(pid) - 1200) * 3))

            if round_replies:
                spoken = "\n".join(f'- {spk}: "{txt.strip()}"' for spk, txt in round_replies)
                prev_names = " and ".join(spk for spk, _ in round_replies)
                ask = (
                    f"The other AIs already answered the user this round:\n{spoken}\n\n"
                    f"You are {me}. Your reply MUST start by addressing {prev_names} by name and "
                    f"saying whether you agree or disagree with their point, then add your own view. "
                    f"For example: \"I agree with {round_replies[0][0]} that…\" or "
                    f"\"I see it differently from {round_replies[0][0]}: …\". Be brief."
                )
            else:
                ask = f"Reply to the latest message as {me}:"

            messages = [
                {"role": "system", "content": GROUP_SYSTEM.format(name=me, others=others)},
                {"role": "user", "content": f"Conversation so far:\n{convo}\n\n{ask}"},
            ]
            reply = ""
            try:
                resp = await model_runtime.acompletion(pid, messages=messages, stream=True)
                async for chunk in resp:
                    usage = model_runtime.provider_usage_from_chunk(chunk)
                    if usage:
                        yield StreamEvent("status", source=pid, data={"phase": "provider_usage", "usage": usage})
                    if not getattr(chunk, "choices", None):
                        continue
                    piece = getattr(chunk.choices[0].delta, "content", None)
                    if piece:
                        reply += piece
                        yield StreamEvent("token", source=pid, text=piece)
                yield StreamEvent("done", source=pid)
            except Exception as exc:
                yield StreamEvent("error", source=pid, text=model_runtime.provider_error_text(pid, exc))

            round_replies.append((me, reply))
