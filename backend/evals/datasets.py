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

DATASETS: dict[str, list[EvalItem]] = {
    "arithmetic": ARITHMETIC,
}


def get_dataset(name: str, limit: int | None = None) -> list[EvalItem]:
    items = DATASETS[name]
    return items[:limit] if limit else items
