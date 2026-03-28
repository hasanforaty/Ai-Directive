"""Eval harness entrypoint — compare single-model vs council on a dataset.

    cd backend && uv run python -m evals.run                  # auto-picks local models
    uv run python -m evals.run --single ollama/x --members ollama/x,ollama/y --judge ollama/x

Prints accuracy, the call-cost proxy, cost-per-correct, and a paired McNemar test
(single vs council). Verifiable datasets only — no LLM judge in the loop, so the
numbers are checkable. NB: this can show council scoring **below** single; that's
the point of the negative control — we report it rather than assume a win.
"""

from __future__ import annotations

import argparse
import asyncio

from app import db, registry

from .datasets import get_dataset
from .metrics import accuracy, cost_per_correct, mcnemar
from .runner import Arm, ArmResult, run_arm


async def _auto_models(n: int = 3) -> list[str]:
    """Pick up to n local chat models for a zero-config run."""
    models = await registry.list_models()
    local = [m["id"] for m in models if m.get("type") == "local" and m.get("chat", True)]
    return local[:n]


def format_report(dataset: str, single: ArmResult, council: ArmResult) -> str:
    out = [f"\nEval: {dataset}  ({len(single.results)} items, verifiable/exact-match)\n"]
    out.append(f"{'arm':<10} {'model(s)':<40} {'acc':>6} {'calls/item':>11} {'cost/correct':>13}")
    for r in (single, council):
        models = r.arm.model_id if r.arm.pattern_id != "council" else f"{len(r.arm.members)} + judge"
        acc = accuracy(r.correct_flags)
        cpc = cost_per_correct(r.arm.calls_per_item(), r.correct_flags)
        out.append(f"{r.arm.name:<10} {models:<40} {acc:>6.0%} {r.arm.calls_per_item():>11} {cpc:>13.2f}")

    mc = mcnemar(single.correct_flags, council.correct_flags)
    out.append(f"\nMcNemar (single→council): single-only-correct={mc.b}  council-only-correct={mc.c}  "
               f"p={mc.p_value:.3f}")
    out.append(f"  → {mc.note}; "
               + ("significant at 0.05" if mc.p_value < 0.05 else "NOT significant — no proven difference"))
    out.append("\nNote: verifiable set only. Council costs more calls; only claim a win when it is "
               "BOTH more accurate AND the McNemar p is significant. Add a negative-control dataset "
               "(e.g. TruthfulQA) before publishing any moat claim.\n")
    return "\n".join(out)


async def run_comparison(dataset: str, single_model: str, members: list[str],
                         judge: str, limit: int | None) -> str:
    items = get_dataset(dataset, limit)
    single = await run_arm(Arm("single", "single_chat", single_model), items)
    council = await run_arm(
        Arm("council", "council", members[0], members=members, judge=judge), items)
    return format_report(dataset, single, council)


def _split(csv: str | None) -> list[str]:
    return [s.strip() for s in csv.split(",") if s.strip()] if csv else []


async def _amain() -> None:
    ap = argparse.ArgumentParser(description="Compare single vs council on a verifiable dataset.")
    ap.add_argument("--dataset", default="arithmetic")
    ap.add_argument("--single", help="single-arm model id (default: first local model)")
    ap.add_argument("--members", help="comma-separated council member model ids")
    ap.add_argument("--judge", help="council judge model id")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    db.init_db()        # ensure the settings table exists (registry reads the Ollama host)
    auto = await _auto_models()
    single = args.single or (auto[0] if auto else None)
    members = _split(args.members) or auto
    judge = args.judge or (members[0] if members else single)
    if not single or not members:
        raise SystemExit("No models available — install a local model or pass --single/--members.")
    print(await run_comparison(args.dataset, single, members, judge, args.limit))


def main() -> None:
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
