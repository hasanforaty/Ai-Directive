"""Eval harness entrypoint — compare interaction patterns on a dataset.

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
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from app import db, registry

from .datasets import (
    DatasetLoadError,
    DatasetManifest,
    EvalItem,
    ManifestDefaults,
    available_datasets,
    get_dataset,
    load_dataset_manifest,
    load_jsonl_dataset,
    read_dataset_manifest,
)
from .metrics import accuracy, cost_per_correct, mcnemar
from .runner import Arm, ArmResult, run_arm

PRESETS: dict[str, dict] = {
    "local-smoke": {"dataset": "arithmetic", "limit": 5, "member_count": 2},
    "negative-control": {"dataset": "truthful_qa_smoke", "limit": None, "member_count": 2},
    "anchoring-negative-control": {"dataset": "misleading_consensus", "limit": None, "member_count": 2},
    "memory-safety": {"dataset": "memory_safety", "limit": None, "member_count": 2},
    "rag-quality": {"dataset": "rag_quality", "limit": None, "member_count": 2},
    "council-3": {"dataset": "arithmetic", "limit": None, "member_count": 3},
    "research-modes": {
        "dataset": "truthful_qa_smoke",
        "limit": None,
        "member_count": 2,
        "include_research_modes": True,
    },
}


@dataclass(frozen=True)
class GateFailure:
    arm: str
    metric: str
    actual: float | None
    limit: float | None
    message: str

    def as_dict(self) -> dict:
        return {
            "arm": self.arm,
            "metric": self.metric,
            "actual": self.actual,
            "limit": self.limit,
            "message": self.message,
        }


@dataclass(frozen=True)
class GateResult:
    passed: bool
    failures: list[GateFailure]

    def as_dict(self) -> dict:
        return {"passed": self.passed, "failures": [failure.as_dict() for failure in self.failures]}


@dataclass(frozen=True)
class GateConfig:
    min_accuracy: dict[str, float] = field(default_factory=dict)
    max_cost_per_correct: dict[str, float] = field(default_factory=dict)
    max_relative_cost: dict[str, float] = field(default_factory=dict)
    relative_baseline: str = "single"

    @property
    def enabled(self) -> bool:
        return bool(self.min_accuracy or self.max_cost_per_correct or self.max_relative_cost)


@dataclass(frozen=True)
class EvalConfig:
    dataset: str
    dataset_file: str | None
    dataset_manifest: str | None
    limit: int | None
    member_count: int
    include_research_modes: bool


class RegressionError(Exception):
    """Raised when a regression gate is configured and at least one check fails."""

    def __init__(self, result: GateResult):
        self.result = result
        super().__init__(format_gate_result(result))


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


def _report_verdict(single_summary: dict, council_summary: dict, p_value: float) -> str:
    if council_summary["accuracy"] > single_summary["accuracy"] and p_value < 0.05:
        return "council_win"
    if council_summary["accuracy"] < single_summary["accuracy"]:
        return "council_regression"
    return "no_proven_difference"


def build_report(dataset: str, single: ArmResult, council: ArmResult,
                 gate_config: GateConfig | None = None,
                 extra_arms: Sequence[ArmResult] | None = None) -> dict:
    single_summary = _arm_summary(single)
    council_summary = _arm_summary(council)
    extra_summaries = [_arm_summary(result) for result in (extra_arms or [])]
    mc = mcnemar(single.correct_flags, council.correct_flags)
    single_cost = single_summary["cost_per_correct"]
    council_cost = council_summary["cost_per_correct"]
    cost_worsened = council_cost > single_cost
    cost_note = "council cost/correct matches single"
    if cost_worsened:
        cost_note = "council cost/correct is worse than single"
    elif council_cost < single_cost:
        cost_note = "council cost/correct is better than single"
    arms = {"single": single_summary, "council": council_summary}
    arms.update({summary["name"]: summary for summary in extra_summaries})
    cost_by_arm = {name: summary["cost_per_correct"] for name, summary in arms.items()}
    report = {
        "dataset": dataset,
        "items": len(single.results),
        "scoring": "normalized expected-answer containment",
        "arms": arms,
        "mcnemar": {"b": mc.b, "c": mc.c, "p_value": mc.p_value, "note": mc.note},
        "efficiency": {
            "single_cost_per_correct": single_cost,
            "council_cost_per_correct": council_cost,
            "council_cost_per_correct_worse": cost_worsened,
            "cost_per_correct_by_arm": cost_by_arm,
            "worse_than_single": {
                name: cost > single_cost
                for name, cost in cost_by_arm.items()
                if name != "single"
            },
            "note": cost_note,
        },
        "verdict": _report_verdict(single_summary, council_summary, mc.p_value),
    }
    if gate_config and gate_config.enabled:
        report["regression_gate"] = evaluate_regression_gates(report, gate_config).as_dict()
    return report


def _fmt_num(value: float | None) -> str:
    if value is None:
        return "n/a"
    if math.isinf(value):
        return "inf"
    return f"{value:.3f}"


def _known_arm(report: dict, arm: str) -> dict | None:
    return report["arms"].get(arm)


def _relative_cost_ratio(arm_cost: float, baseline_cost: float) -> float:
    if math.isinf(arm_cost) and math.isinf(baseline_cost):
        return 1.0
    if math.isinf(baseline_cost):
        return 0.0
    if baseline_cost == 0:
        return float("inf") if arm_cost > 0 else 0.0
    return arm_cost / baseline_cost


def evaluate_regression_gates(report: dict, config: GateConfig) -> GateResult:
    failures: list[GateFailure] = []

    for arm, minimum in config.min_accuracy.items():
        summary = _known_arm(report, arm)
        if summary is None:
            failures.append(GateFailure(arm, "accuracy", None, minimum, f"unknown arm '{arm}'"))
            continue
        actual = summary["accuracy"]
        if actual < minimum:
            failures.append(GateFailure(
                arm,
                "accuracy",
                actual,
                minimum,
                f"{arm} accuracy {_fmt_num(actual)} is below minimum {_fmt_num(minimum)}",
            ))

    for arm, ceiling in config.max_cost_per_correct.items():
        summary = _known_arm(report, arm)
        if summary is None:
            failures.append(GateFailure(arm, "cost_per_correct", None, ceiling, f"unknown arm '{arm}'"))
            continue
        actual = summary["cost_per_correct"]
        if actual > ceiling:
            failures.append(GateFailure(
                arm,
                "cost_per_correct",
                actual,
                ceiling,
                f"{arm} cost/correct {_fmt_num(actual)} exceeds ceiling {_fmt_num(ceiling)}",
            ))

    baseline = _known_arm(report, config.relative_baseline)
    for arm, multiplier in config.max_relative_cost.items():
        summary = _known_arm(report, arm)
        if summary is None:
            failures.append(GateFailure(arm, "relative_cost", None, multiplier, f"unknown arm '{arm}'"))
            continue
        if baseline is None:
            failures.append(GateFailure(
                arm,
                "relative_cost",
                None,
                multiplier,
                f"unknown relative-cost baseline '{config.relative_baseline}'",
            ))
            continue
        actual = _relative_cost_ratio(summary["cost_per_correct"], baseline["cost_per_correct"])
        if actual > multiplier:
            no_gain = summary["accuracy"] <= baseline["accuracy"]
            reason = "; no accuracy gain over baseline" if no_gain else ""
            failures.append(GateFailure(
                arm,
                "relative_cost",
                actual,
                multiplier,
                f"{arm} cost/correct is {_fmt_num(actual)}x {config.relative_baseline}, "
                f"above max {_fmt_num(multiplier)}x{reason}",
            ))

    return GateResult(passed=not failures, failures=failures)


def enforce_regression_gates(report: dict) -> None:
    gate = report.get("regression_gate")
    if not gate or gate["passed"]:
        return
    failures = [
        GateFailure(
            arm=failure["arm"],
            metric=failure["metric"],
            actual=failure["actual"],
            limit=failure["limit"],
            message=failure["message"],
        )
        for failure in gate["failures"]
    ]
    raise RegressionError(GateResult(False, failures))


def format_gate_result(result: GateResult | dict) -> str:
    if isinstance(result, dict):
        failures = result["failures"]
        passed = result["passed"]
    else:
        failures = [failure.as_dict() for failure in result.failures]
        passed = result.passed
    if passed:
        return "Regression gate: PASS"
    lines = ["Regression gate: FAIL"]
    for failure in failures:
        lines.append(
            f"  - {failure['arm']} {failure['metric']}: {failure['message']}"
        )
    return "\n".join(lines)


def format_report_dict(report: dict) -> str:
    out = [f"\nEval: {report['dataset']}  ({report['items']} items, verifiable/expected-answer)\n"]
    out.append(f"{'arm':<14} {'pattern':<18} {'model(s)':<32} {'acc':>6} {'calls/item':>11} {'cost/correct':>13}")
    for arm in report["arms"].values():
        models = arm["model_id"]
        if arm["pattern_id"] in {"council", "debate"}:
            models = f"{len(arm['members'])} + judge"
        out.append(
            f"{arm['name']:<14} {arm['pattern_id']:<18} {models:<32} "
            f"{arm['accuracy']:>6.0%} {arm['calls_per_item']:>11} {arm['cost_per_correct']:>13.2f}"
        )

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
    gate = report.get("regression_gate")
    if gate:
        out.append("")
        out.append(format_gate_result(gate))
    out.append(f"\nVerdict: {report['verdict']}")
    out.append("\nNote: verifiable set only. Council costs more calls; only claim a win when it is "
               "BOTH more accurate AND the McNemar p is significant. Run the negative-control preset "
               "before publishing any moat claim.\n")
    return "\n".join(out)


def format_markdown_report(report: dict) -> str:
    mc = report["mcnemar"]
    rows = [
        "| Arm | Pattern | Accuracy | Correct | Calls/item | Cost/correct |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for arm in report["arms"].values():
        rows.append(
            f"| {arm['name']} | `{arm['pattern_id']}` | {arm['accuracy']:.0%} | {arm['correct']}/{arm['items']} | "
            f"{arm['calls_per_item']} | {arm['cost_per_correct']:.2f} |"
        )
    body = [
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
    ]
    gate = report.get("regression_gate")
    if gate:
        body.extend([
            "## Regression Gate",
            "",
            f"Status: `{'PASS' if gate['passed'] else 'FAIL'}`",
            "",
        ])
        if gate["failures"]:
            body.extend(f"- {failure['message']}" for failure in gate["failures"])
            body.append("")
    body.extend([
        "## Notes",
        "Only claim an orchestration win when accuracy improves and McNemar is significant. "
        "Run a negative-control preset before using the result as product evidence.",
        "",
    ])
    return "\n".join(body)


def load_eval_items(dataset: str, limit: int | None = None,
                    dataset_file: str | Path | None = None,
                    dataset_manifest: str | Path | None = None,
                    manifest: DatasetManifest | None = None) -> tuple[str, list[EvalItem]]:
    if dataset_manifest:
        loaded = load_dataset_manifest(dataset_manifest, limit=limit, manifest=manifest)
        return loaded.label, loaded.items
    if dataset_file:
        label = f"jsonl:{dataset_file}"
        return label, load_jsonl_dataset(dataset_file, limit)
    return dataset, get_dataset(dataset, limit)


async def run_comparison_report(dataset: str, single_model: str, members: list[str],
                                judge: str, limit: int | None,
                                gate_config: GateConfig | None = None,
                                dataset_file: str | Path | None = None,
                                dataset_manifest: str | Path | None = None,
                                manifest: DatasetManifest | None = None,
                                include_research_modes: bool = False) -> dict:
    dataset_label, items = load_eval_items(
        dataset,
        limit,
        dataset_file,
        dataset_manifest=dataset_manifest,
        manifest=manifest,
    )
    single = await run_arm(Arm("single", "single_chat", single_model), items)
    council = await run_arm(
        Arm("council", "council", members[0], members=members, judge=judge), items)
    extra_arms: list[ArmResult] = []
    if include_research_modes:
        extra_arms = [
            await run_arm(Arm("solo", "solo_performance", single_model), items),
            await run_arm(Arm("refine", "self_refine", single_model), items),
            await run_arm(Arm("debate", "debate", members[0], members=members, judge=judge), items),
        ]
    return build_report(dataset_label, single, council, gate_config, extra_arms=extra_arms)


async def run_comparison(dataset: str, single_model: str, members: list[str],
                         judge: str, limit: int | None) -> str:
    return format_report_dict(await run_comparison_report(dataset, single_model, members, judge, limit))


def _split(csv: str | None) -> list[str]:
    return [s.strip() for s in csv.split(",") if s.strip()] if csv else []


def _arm_float(value: str) -> tuple[str, float]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("expected ARM=VALUE")
    arm, raw = value.split("=", 1)
    arm = arm.strip()
    if not arm:
        raise argparse.ArgumentTypeError("arm must not be empty")
    try:
        threshold = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("value must be a number") from exc
    if threshold < 0:
        raise argparse.ArgumentTypeError("value must be non-negative")
    return arm, threshold


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Compare single vs council on a verifiable dataset.")
    ap.add_argument("--preset", choices=sorted(PRESETS), help="repeatable eval setup")
    ap.add_argument("--dataset", choices=available_datasets(), default="arithmetic")
    dataset_source = ap.add_mutually_exclusive_group()
    dataset_source.add_argument(
        "--dataset-file",
        help="local JSONL dataset path (overrides --dataset/preset dataset)",
    )
    dataset_source.add_argument(
        "--dataset-manifest",
        help="local JSON manifest listing one or more JSONL datasets",
    )
    ap.add_argument("--single", help="single-arm model id (default: first local model)")
    ap.add_argument("--members", help="comma-separated council member model ids")
    ap.add_argument("--judge", help="council judge model id")
    ap.add_argument("--member-count", type=int, default=None, help="auto-selected council size when --members is omitted")
    ap.add_argument(
        "--include-research-modes",
        action="store_true",
        help="also evaluate solo_performance, self_refine, and debate arms",
    )
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--json-out", help="write stable JSON report to this path")
    ap.add_argument("--markdown-out", help="write Markdown report to this path")
    ap.add_argument(
        "--min-accuracy",
        action="append",
        type=_arm_float,
        default=[],
        metavar="ARM=FLOAT",
        help="enable regression gate: fail when an arm's accuracy is below FLOAT",
    )
    ap.add_argument(
        "--max-cost-per-correct",
        action="append",
        type=_arm_float,
        default=[],
        metavar="ARM=FLOAT",
        help="enable regression gate: fail when an arm spends more calls per correct answer than FLOAT",
    )
    ap.add_argument(
        "--max-relative-cost",
        action="append",
        type=_arm_float,
        default=[],
        metavar="ARM=FLOAT",
        help="enable regression gate: fail when an arm's cost/correct multiplier exceeds FLOAT vs baseline",
    )
    ap.add_argument(
        "--relative-cost-baseline",
        default="single",
        help="baseline arm for --max-relative-cost (default: single)",
    )
    return ap


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def _gate_float_map(value: Any, manifest_path: Path, key: str) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise DatasetLoadError(f"{manifest_path}: key 'defaults.gates.{key}': must be an object")
    parsed: dict[str, float] = {}
    for arm, raw in value.items():
        if not isinstance(arm, str) or not arm.strip():
            raise DatasetLoadError(
                f"{manifest_path}: key 'defaults.gates.{key}': "
                "arm names must be non-empty strings"
            )
        if not isinstance(raw, int | float) or isinstance(raw, bool):
            raise DatasetLoadError(
                f"{manifest_path}: key 'defaults.gates.{key}.{arm}': "
                "must be a non-negative number"
            )
        number = float(raw)
        if number < 0:
            raise DatasetLoadError(f"{manifest_path}: key 'defaults.gates.{key}.{arm}': must be non-negative")
        parsed[arm.strip()] = number
    return parsed


def _gate_defaults_from_manifest(defaults: ManifestDefaults | None,
                                 manifest_path: Path | None = None) -> GateConfig:
    if not defaults or not defaults.gates:
        return GateConfig()
    if manifest_path is None:
        manifest_path = Path("<manifest>")
    gates = defaults.gates
    relative_baseline = gates.get("relative_baseline", "single")
    if not isinstance(relative_baseline, str) or not relative_baseline.strip():
        raise DatasetLoadError(f"{manifest_path}: key 'defaults.gates.relative_baseline': must be a string")
    return GateConfig(
        min_accuracy=_gate_float_map(gates.get("min_accuracy"), manifest_path, "min_accuracy"),
        max_cost_per_correct=_gate_float_map(
            gates.get("max_cost_per_correct"),
            manifest_path,
            "max_cost_per_correct",
        ),
        max_relative_cost=_gate_float_map(gates.get("max_relative_cost"), manifest_path, "max_relative_cost"),
        relative_baseline=relative_baseline.strip(),
    )


def gate_config_from_args(args: argparse.Namespace,
                          manifest: DatasetManifest | None = None,
                          raw_args: set[str] | None = None) -> GateConfig:
    raw = raw_args if raw_args is not None else _raw_args()
    manifest_config = _gate_defaults_from_manifest(
        manifest.defaults if manifest else None,
        manifest.path if manifest else None,
    )
    min_accuracy = dict(manifest_config.min_accuracy)
    max_cost_per_correct = dict(manifest_config.max_cost_per_correct)
    max_relative_cost = dict(manifest_config.max_relative_cost)
    min_accuracy.update(dict(args.min_accuracy))
    max_cost_per_correct.update(dict(args.max_cost_per_correct))
    max_relative_cost.update(dict(args.max_relative_cost))
    relative_baseline = (
        args.relative_cost_baseline
        if "--relative-cost-baseline" in raw
        else manifest_config.relative_baseline
    )
    return GateConfig(
        min_accuracy=min_accuracy,
        max_cost_per_correct=max_cost_per_correct,
        max_relative_cost=max_relative_cost,
        relative_baseline=relative_baseline,
    )


def eval_config_from_args(args: argparse.Namespace, raw_args: set[str] | None = None,
                          manifest: DatasetManifest | None = None) -> EvalConfig:
    raw = raw_args if raw_args is not None else _raw_args()
    preset = PRESETS.get(args.preset or "", {})
    dataset = args.dataset if "--dataset" in raw else preset.get("dataset", args.dataset)
    manifest_limit = manifest.defaults.limit if manifest else None
    limit = (
        args.limit
        if args.limit is not None
        else manifest_limit
        if manifest_limit is not None
        else preset.get("limit")
    )
    member_count = args.member_count or preset.get("member_count") or 3
    return EvalConfig(
        dataset=dataset,
        dataset_file=args.dataset_file,
        dataset_manifest=args.dataset_manifest,
        limit=limit,
        member_count=member_count,
        include_research_modes=bool(args.include_research_modes or preset.get("include_research_modes")),
    )


async def _amain() -> None:
    args = parse_args()
    try:
        manifest = read_dataset_manifest(args.dataset_manifest) if args.dataset_manifest else None
        config = eval_config_from_args(args, manifest=manifest)
        gate_config = gate_config_from_args(args, manifest=manifest)
    except DatasetLoadError as exc:
        raise SystemExit(str(exc)) from exc

    db.init_db()        # ensure the settings table exists (registry reads the Ollama host)
    auto = await _auto_models(max(config.member_count, 1))
    single = args.single or (auto[0] if auto else None)
    members = _split(args.members) or auto[:config.member_count]
    judge = args.judge or (members[0] if members else single)
    if not single or not members:
        raise SystemExit("No models available — install a local model or pass --single/--members.")
    try:
        report = await run_comparison_report(
            config.dataset,
            single,
            members,
            judge,
            config.limit,
            gate_config,
            dataset_file=config.dataset_file,
            dataset_manifest=config.dataset_manifest,
            manifest=manifest,
            include_research_modes=config.include_research_modes,
        )
    except DatasetLoadError as exc:
        raise SystemExit(str(exc)) from exc
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, sort_keys=True))
    if args.markdown_out:
        Path(args.markdown_out).write_text(format_markdown_report(report))
    print(format_report_dict(report))
    try:
        enforce_regression_gates(report)
    except RegressionError as exc:
        print(str(exc))
        raise SystemExit(1) from exc


def _raw_args() -> set[str]:
    import sys
    return {arg.split("=", 1)[0] for arg in sys.argv[1:]}


def main() -> None:
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
