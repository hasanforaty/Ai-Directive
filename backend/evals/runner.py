"""Run a dataset through a real interaction pattern and score each answer.

An *arm* is one configuration under test (e.g. single_chat on model X, or council
with members [X,Y,Z] + judge J). We drive the SAME `patterns/` code the app uses
— this measures the real product, not a reimplementation — collect the final
answer from the event stream, and exact-score it against the gold answer.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.patterns import ChatRequest, get_pattern

from .datasets import EvalItem, score_item


@dataclass
class Arm:
    name: str                       # display label
    pattern_id: str                 # 'single_chat' | 'council' | research modes
    model_id: str                   # primary model
    members: list[str] = field(default_factory=list)   # council panel
    judge: str = ""                                     # council judge

    def options(self) -> dict:
        if self.pattern_id in {"council", "debate"}:
            return {"members": self.members or [self.model_id], "judge": self.judge or self.model_id}
        return {}

    def calls_per_item(self) -> int:
        """Model-call cost proxy per item."""
        if self.pattern_id == "council":
            return len(self.members or [self.model_id]) + 1   # members + judge
        if self.pattern_id == "debate":
            return (len(self.members or [self.model_id]) * 2) + 1   # answers + critiques + judge
        if self.pattern_id == "self_refine":
            return 3   # draft + critique + revise
        if self.pattern_id == "self_moa":
            return 4   # three candidates + aggregate
        return 1


@dataclass
class ItemResult:
    item_id: str
    answer: str
    correct: bool


@dataclass
class ArmResult:
    arm: Arm
    results: list[ItemResult]

    @property
    def correct_flags(self) -> list[bool]:
        return [r.correct for r in self.results]


async def _collect_answer(stream) -> str:
    """Accumulate the streamed answer; the judge's text for council, else the model's."""
    by_source: dict[str, str] = {}
    async for ev in stream:
        if ev.type == "token":
            by_source[ev.source] = by_source.get(ev.source, "") + ev.text
    if "judge" in by_source:
        return by_source["judge"]
    return next((v for v in by_source.values() if v), "")


async def run_arm(arm: Arm, items: list[EvalItem]) -> ArmResult:
    pattern = get_pattern(arm.pattern_id)
    if pattern is None:
        raise ValueError(f"unknown pattern '{arm.pattern_id}'")
    results: list[ItemResult] = []
    for item in items:
        req = ChatRequest(messages=[{"role": "user", "content": item.question}],
                          model_id=arm.model_id, options=arm.options())
        try:
            answer = await _collect_answer(pattern.stream(req))
        except Exception as exc:                       # a model/network failure scores as wrong
            answer = f"[error: {exc}]"
        results.append(ItemResult(item.id, answer, score_item(answer, item)))
    return ArmResult(arm, results)
