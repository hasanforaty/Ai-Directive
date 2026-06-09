"""Pattern registry.

A "pattern" is one interaction concept (single chat, council, group chat,
build workspace...). v1 ships only single_chat, but the seam is here so the
next concept is a new file, not a refactor.
"""

from .base import Pattern, ChatRequest, StreamEvent
from .single_chat import SingleChatPattern
from .council import CouncilPattern
from .group_chat import GroupChatPattern
from .agent import AgentPattern
from .team import TeamPattern
from .solo_performance import SoloPerformancePattern
from .self_refine import SelfRefinePattern
from .debate import DebatePattern
from .self_moa import SelfMoAPattern

# id -> instance. Add new patterns here as you build them.
PATTERNS: dict[str, Pattern] = {
    p.id: p for p in [
        SingleChatPattern(),
        CouncilPattern(),
        GroupChatPattern(),
        AgentPattern(),
        TeamPattern(),
        SoloPerformancePattern(),
        SelfRefinePattern(),
        DebatePattern(),
        SelfMoAPattern(),
    ]
}


def get_pattern(pattern_id: str) -> Pattern | None:
    return PATTERNS.get(pattern_id)


def list_patterns() -> list[dict]:
    return [{"id": p.id, "name": p.name, "description": p.description} for p in PATTERNS.values()]


__all__ = ["Pattern", "ChatRequest", "StreamEvent", "PATTERNS", "get_pattern", "list_patterns"]
