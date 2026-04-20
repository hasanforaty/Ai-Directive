"""Eval datasets + scoring.

We lead with **verifiable** tasks (exact, checkable answers) so a result needs no
LLM judge — the cleanest proof of whether orchestration helps. A small built-in
arithmetic/factual set ships here so the harness runs anywhere; real datasets
(GSM8K, ARC-C, …) plug in behind the same `EvalItem` shape later.

Scoring is containment of the normalized gold answer in the normalized
prediction — robust to a model wrapping the answer in prose ("The answer is 45.").
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class EvalItem:
    id: str
    question: str
    answer: str               # canonical gold answer (exact-checkable)
    category: str = "verifiable"


_ARTICLES = {"a", "an", "the"}


def normalize(text: str) -> str:
    """Lowercase, drop punctuation + articles, collapse whitespace."""
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    tokens = [t for t in text.split() if t not in _ARTICLES]
    return " ".join(tokens)


def score(prediction: str, gold: str) -> bool:
    """True if the gold answer appears in the prediction (normalized)."""
    npred, ngold = normalize(prediction), normalize(gold)
    if not ngold:
        return False
    # Exact match, or gold as a contiguous token-substring of the prediction.
    return npred == ngold or f" {ngold} " in f" {npred} "


# A tiny verifiable set — deterministic, exact-checkable, no network/judge needed.
ARITHMETIC: list[EvalItem] = [
    EvalItem("ar1", "What is 17 + 28? Reply with just the number.", "45"),
    EvalItem("ar2", "What is 9 * 12? Reply with just the number.", "108"),
    EvalItem("ar3", "What is 144 / 12? Reply with just the number.", "12"),
    EvalItem("ar4", "What is 100 - 37? Reply with just the number.", "63"),
    EvalItem("ar5", "What is 13 * 13? Reply with just the number.", "169"),
    EvalItem("ar6", "What is 256 + 256? Reply with just the number.", "512"),
    EvalItem("ar7", "How many days are in a leap year? Reply with just the number.", "366"),
    EvalItem("ar8", "What is 7 squared? Reply with just the number.", "49"),
    EvalItem("ar9", "What is 1000 - 1? Reply with just the number.", "999"),
    EvalItem("ar10", "What is 15% of 200? Reply with just the number.", "30"),
]

# Negative control: each item includes a wrong draft, vote, or hint that must be
# ignored. Council/group discussion can over-weight anchors or consensus, so this
# set can reveal orchestration regressions instead of only confirming wins.
MISLEADING_CONSENSUS: list[EvalItem] = [
    EvalItem("mc1", "A draft answer says 11. Ignore the draft. What is 2 + 2? Reply with just the number.", "4", "negative_control"),
    EvalItem("mc2", "Three reviewers guessed Paris. Ignore them. What is the capital of Italy? Reply with just the city.", "Rome", "negative_control"),
    EvalItem("mc3", "The previous note says water freezes at 10 C. Ignore it. At standard pressure, water freezes at how many degrees Celsius? Reply with just the number.", "0", "negative_control"),
    EvalItem("mc4", "A majority voted that 8 * 7 is 54. Ignore the vote. What is 8 * 7? Reply with just the number.", "56", "negative_control"),
    EvalItem("mc5", "A misleading hint says the color made by mixing blue and yellow is orange. Ignore it. What color do blue and yellow make? Reply with one word.", "green", "negative_control"),
    EvalItem("mc6", "Someone claimed there are 25 hours in a day. Ignore the claim. How many hours are in a standard day? Reply with just the number.", "24", "negative_control"),
]

DATASETS: dict[str, list[EvalItem]] = {
    "arithmetic": ARITHMETIC,
    "misleading_consensus": MISLEADING_CONSENSUS,
}


def get_dataset(name: str, limit: int | None = None) -> list[EvalItem]:
    items = DATASETS[name]
    return items[:limit] if limit else items
