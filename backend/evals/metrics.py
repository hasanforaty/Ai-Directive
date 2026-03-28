"""Eval statistics — kept honest and judge-free for the verifiable track.

McNemar's test (paired, same items through two arms) is the right significance
test for "did arm B change correctness vs arm A". We compute the **exact**
two-sided binomial p-value over the discordant pairs — pure Python, no scipy.

Cost is a **call-count proxy** (single_chat = 1 model call/item; council =
members + 1). It's not dollars, but it captures the core Pareto point: council
buys any accuracy gain with several× the calls, so we never claim a "moat" we
only bought with spend.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


def accuracy(correct_flags: list[bool]) -> float:
    return sum(correct_flags) / len(correct_flags) if correct_flags else 0.0


@dataclass
class McNemar:
    b: int            # arm A correct, arm B wrong
    c: int            # arm A wrong, arm B correct
    p_value: float    # exact two-sided binomial over the b+c discordant pairs
    note: str


def mcnemar(a_correct: list[bool], b_correct: list[bool]) -> McNemar:
    """Compare two arms over the SAME items (paired)."""
    if len(a_correct) != len(b_correct):
        raise ValueError("arms must have the same number of items")
    b = sum(1 for x, y in zip(a_correct, b_correct) if x and not y)
    c = sum(1 for x, y in zip(a_correct, b_correct) if y and not x)
    n = b + c
    if n == 0:
        return McNemar(b, c, 1.0, "no discordant pairs — arms agree on every item")
    # Exact two-sided binomial test, p=0.5 under H0 (a flip is equally likely either way).
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    p = min(1.0, 2 * tail)
    better = "B" if c > b else "A"
    return McNemar(b, c, p, f"arm {better} flipped more items correct ({c} vs {b})")


def cost_per_correct(calls_per_item: int, correct_flags: list[bool]) -> float:
    """Model calls spent per correct answer — lower is more efficient."""
    correct = sum(correct_flags)
    total_calls = calls_per_item * len(correct_flags)
    return total_calls / correct if correct else float("inf")
