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
import json
from pathlib import Path

from app import db, registry

from .datasets import available_datasets, get_dataset
from .metrics import accuracy, cost_per_correct, mcnemar
from .runner import Arm, ArmResult, run_arm

PRESETS: dict[str, dict] = {
    "local-smoke": {"dataset": "arithmetic", "limit": 5, "member_count": 2},
    "negative-control": {"dataset": "truthful_qa_smoke", "limit": None, "member_count": 2},
    "anchoring-negative-control": {"dataset": "misleading_consensus", "limit": None, "member_count": 2},
    "council-3": {"dataset": "arithmetic", "limit": None, "member_count": 3},
}


async def _auto_models(n: int = 3) -> list[str]:
    """Pick up to n local chat models for a zero-config run."""
    models = await registry.list_models()
    local = [m["id"] for m in models if m.get("type") == "local" and m.get("chat", True)]
    return local[:n]


def _arm_summary(result: ArmResult) -> dict:
    flags = result.correct_flags
    return {
        "name": result.arm.name,
        "pattern_id": result.arm.pattern_id,
        "model_id": result.arm.model_id,
        "members": result.arm.members,
        "judge": result.arm.judge,
        "items": len(flags),
        "correct": sum(flags),
        "accuracy": accuracy(flags),
        "calls_per_item": result.arm.calls_per_item(),
        "cost_per_correct": cost_per_correct(result.arm.calls_per_item(), flags),
        "results": [
            {"item_id": r.item_id, "answer": r.answer, "correct": r.correct}
            for r in result.results
        ],
    }


def build_report(dataset: str, single: ArmResult, council: ArmResult) -> dict:
    single_summary = _arm_summary(single)
    council_summary = _arm_summary(council)
    mc = mcnemar(single.correct_flags, council.correct_flags)
    single_cost = single_summary["cost_per_correct"]
    council_cost = council_summary["cost_per_correct"]
    cost_worsened = council_cost > single_cost
    verdict = "no_proven_difference"
    if council_summary["accuracy"] > single_summary["accuracy"] and mc.p_value < 0.05:
        verdict = "council_win"
    elif council_summary["accuracy"] < single_summary["accuracy"]:
        verdict = "council_regression"
    cost_note = "council cost/correct matches single"
    if cost_worsened:
        cost_note = "council cost/correct is worse than single"
    elif council_cost < single_cost:
        cost_note = "council cost/correct is better than single"
    return {
        "dataset": dataset,
        "items": len(single.results),
        "scoring": "normalized expected-answer containment",
        "arms": {"single": single_summary, "council": council_summary},
        "mcnemar": {"b": mc.b, "c": mc.c, "p_value": mc.p_value, "note": mc.note},
        "efficiency": {
            "single_cost_per_correct": single_cost,
            "council_cost_per_correct": council_cost,
            "council_cost_per_correct_worse": cost_worsened,
            "note": cost_note,
        },
        "verdict": verdict,
    }


def format_report_dict(report: dict) -> str:
    single = report["arms"]["single"]
    council = report["arms"]["council"]
    out = [f"\nEval: {report['dataset']}  ({report['items']} items, verifiable/expected-answer)\n"]
    out.append(f"{'arm':<10} {'model(s)':<40} {'acc':>6} {'calls/item':>11} {'cost/correct':>13}")
    for arm in (single, council):
        models = arm["model_id"] if arm["pattern_id"] != "council" else f"{len(arm['members'])} + judge"
        out.append(f"{arm['name']:<10} {models:<40} {arm['accuracy']:>6.0%} {arm['calls_per_item']:>11} {arm['cost_per_correct']:>13.2f}")

    mc = report["mcnemar"]
    out.append(f"\nMcNemar (single->council): single-only-correct={mc['b']}  council-only-correct={mc['c']}  "
               f"p={mc['p_value']:.3f}")
    out.append(f"  -> {mc['note']}; "
               + ("significant at 0.05" if mc["p_value"] < 0.05 else "NOT significant - no proven difference"))
    efficiency = report["efficiency"]
    out.append(
        "Cost/correct: "
        f"{efficiency['note']} "
        f"({efficiency['council_cost_per_correct']:.2f} vs "
        f"{efficiency['single_cost_per_correct']:.2f})."
    )
    out.append(f"\nVerdict: {report['verdict']}")
    out.append("\nNote: verifiable set only. Council costs more calls; only claim a win when it is "
               "BOTH more accurate AND the McNemar p is significant. Run the negative-control preset "
               "before publishing any moat claim.\n")
    return "\n".join(out)


def format_markdown_report(report: dict) -> str:
    single = report["arms"]["single"]
    council = report["arms"]["council"]
    mc = report["mcnemar"]
    rows = [
        "| Arm | Accuracy | Correct | Calls/item | Cost/correct |",
        "|---|---:|---:|---:|---:|",
    ]
    for arm in (single, council):
        rows.append(
            f"| {arm['name']} | {arm['accuracy']:.0%} | {arm['correct']}/{arm['items']} | "
            f"{arm['calls_per_item']} | {arm['cost_per_correct']:.2f} |"
        )
    return "\n".join([
        f"# Eval Report: {report['dataset']}",
        "",
        f"- Items: {report['items']}",
        f"- Scoring: {report['scoring']}",
        f"- Verdict: `{report['verdict']}`",
        f"- McNemar: b={mc['b']}, c={mc['c']}, p={mc['p_value']:.3f}",
        f"- Efficiency: {report['efficiency']['note']} "
        f"({report['efficiency']['council_cost_per_correct']:.2f} vs "
        f"{report['efficiency']['single_cost_per_correct']:.2f} cost/correct)",
        "",
        *rows,
        "",
        "## Notes",
        "Only claim an orchestration win when accuracy improves and McNemar is significant. "
        "Run a negative-control preset before using the result as product evidence.",
        "",
    ])


async def run_comparison_report(dataset: str, single_model: str, members: list[str],
                                judge: str, limit: int | None) -> dict:
    items = get_dataset(dataset, limit)
    single = await run_arm(Arm("single", "single_chat", single_model), items)
    council = await run_arm(
        Arm("council", "council", members[0], members=members, judge=judge), items)
    return build_report(dataset, single, council)


async def run_comparison(dataset: str, single_model: str, members: list[str],
                         judge: str, limit: int | None) -> str:
    return format_report_dict(await run_comparison_report(dataset, single_model, members, judge, limit))


def _split(csv: str | None) -> list[str]:
    return [s.strip() for s in csv.split(",") if s.strip()] if csv else []


async def _amain() -> None:
    ap = argparse.ArgumentParser(description="Compare single vs council on a verifiable dataset.")
    ap.add_argument("--preset", choices=sorted(PRESETS), help="repeatable eval setup")
    ap.add_argument("--dataset", choices=available_datasets(), default="arithmetic")
    ap.add_argument("--single", help="single-arm model id (default: first local model)")
    ap.add_argument("--members", help="comma-separated council member model ids")
    ap.add_argument("--judge", help="council judge model id")
    ap.add_argument("--member-count", type=int, default=None, help="auto-selected council size when --members is omitted")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--json-out", help="write stable JSON report to this path")
    ap.add_argument("--markdown-out", help="write Markdown report to this path")
    args = ap.parse_args()
    preset = PRESETS.get(args.preset or "", {})
    dataset = args.dataset if "--dataset" in _raw_args() else preset.get("dataset", args.dataset)
    limit = args.limit if args.limit is not None else preset.get("limit")
    member_count = args.member_count or preset.get("member_count") or 3

    db.init_db()        # ensure the settings table exists (registry reads the Ollama host)
    auto = await _auto_models(max(member_count, 1))
    single = args.single or (auto[0] if auto else None)
    members = _split(args.members) or auto[:member_count]
    judge = args.judge or (members[0] if members else single)
    if not single or not members:
        raise SystemExit("No models available — install a local model or pass --single/--members.")
    report = await run_comparison_report(dataset, single, members, judge, limit)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, sort_keys=True))
    if args.markdown_out:
        Path(args.markdown_out).write_text(format_markdown_report(report))
    print(format_report_dict(report))


def _raw_args() -> set[str]:
    import sys
    return {arg.split("=", 1)[0] for arg in sys.argv[1:]}


def main() -> None:
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
