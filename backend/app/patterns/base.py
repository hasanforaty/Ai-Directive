"""The Pattern contract every interaction concept implements.

Each pattern takes a ChatRequest and yields StreamEvents. Whether it calls one
model (single chat) or fans out to N models and a judge (council) is entirely
the pattern's business — the API and frontend just render the event stream.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator, Literal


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
