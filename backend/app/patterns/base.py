"""The Pattern contract every interaction concept implements.

Each pattern takes a ChatRequest and yields StreamEvents. Whether it calls one
model (single chat) or fans out to N models and a judge (council) is entirely
the pattern's business — the API and frontend just render the event stream.

Also home to the two helpers every fan-out pattern (council, group) shares:
`seat_labels` gives each member seat a unique event source even when the same
model id is picked twice, and `guard_member` cuts off one hung/slow member so
it can't block the whole round.
"""

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator, Awaitable, Literal

from .. import config


@dataclass
class ChatRequest:
    messages: list[dict]            # [{role, content}, ...] full history
    model_id: str                  # primary model for this turn
    options: dict = field(default_factory=dict)  # pattern-specific extras


@dataclass
class StreamEvent:
    # token: a chunk of assistant text; done: end of a source's turn;
    # error: failure; status: structural signal (e.g. council phase change).
    type: Literal["token", "done", "error", "status"]
    # who produced it (model id / "judge" / agent label) — lets multi-agent
    # patterns label their streams without changing the event shape.
    source: str = "assistant"
    text: str = ""
    data: dict = field(default_factory=dict)


class Pattern(ABC):
    id: str
    name: str
    description: str

    @abstractmethod
    def stream(self, req: ChatRequest) -> AsyncIterator[StreamEvent]:
        """Yield StreamEvents for one user turn."""
        ...


def seat_labels(model_ids: list[str]) -> list[str]:
    """A unique event-source label per member seat.

    Picking the same model twice (self-consistency panels) is legitimate; if
    both seats streamed under the raw model id their tokens would interleave
    into one corrupted answer. Duplicates get ' #2', ' #3', … suffixes.
    """
    counts: dict[str, int] = {}
    labels: list[str] = []
    for mid in model_ids:
        counts[mid] = counts.get(mid, 0) + 1
        labels.append(mid if counts[mid] == 1 else f"{mid} #{counts[mid]}")
    return labels


async def guard_member(
    member: Awaitable[None], model_id: str, seat: str, queue: "asyncio.Queue[StreamEvent]"
) -> None:
    """Run one member coroutine with the round's per-member cut-off.

    A hung or very slow member (a cold model load on a RAM-constrained machine
    can take minutes) must not block the whole round: after
    `config.MEMBER_TIMEOUT_SECONDS` the member is cancelled — which also closes
    its provider stream — and an error event is queued so the round's
    finished-count still adds up and the judge proceeds with the answers
    received. Timeout 0 disables the cut-off.
    """
    timeout = config.MEMBER_TIMEOUT_SECONDS
    try:
        await asyncio.wait_for(member, timeout or None)
    except asyncio.TimeoutError:
        await queue.put(StreamEvent(
            "error", source=seat,
            text=(f"{model_id} produced no complete answer within {int(timeout)}s "
                  "— continuing with the answers received"),
        ))
