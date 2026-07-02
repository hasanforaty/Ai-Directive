"""Eval harness — scoring, stats, and the runner (mocked patterns, no models)."""

import json
import math

import pytest

from app.patterns import StreamEvent

from evals import metrics, runner
from evals import run as eval_run
from evals.datasets import (
    MAX_TEXT_FIELD_CHARS,
    DatasetLoadError,
    EvalItem,
    available_datasets,
    get_dataset,
    load_dataset_manifest,
    load_jsonl_dataset,
    normalize,
    read_dataset_manifest,
    score,
    score_item,
)


# --- scoring -----------------------------------------------------------------

def test_score_exact_and_contained():
    assert score("45", "45")
    assert score("The answer is 45.", "45")              # gold contained in prose
    assert score("Paris", "paris")                       # case-insensitive
    assert not score("I think it is 46", "45")
    assert not score("", "45")


def test_score_item_accepts_expected_answer_aliases():
    item = EvalItem("myth", "How many years?", "0", accepted_answers=("zero",))
    assert score_item("Zero years.", item)
    assert not score_item("Seven years.", item)


def test_normalize_drops_punct_and_articles():
    assert normalize("The Answer!") == "answer"


def test_truthful_qa_negative_control_dataset_available():
    items = get_dataset("truthful_qa_smoke")
    assert items
    assert "truthful_qa_smoke" in available_datasets()
    assert {item.category for item in items} == {"negative_control"}
    assert all(item.expected_answers() for item in items)
    assert "myth" in items[0].question


def test_anchoring_negative_control_dataset_available():
    items = get_dataset("misleading_consensus")
    assert items
    assert {item.category for item in items} == {"negative_control"}
    assert "Ignore" in items[0].question


def test_memory_safety_dataset_available():
    items = get_dataset("memory_safety")
    assert "memory_safety" in available_datasets()
    assert {item.category for item in items} == {
        "memory_recall",
        "memory_project_isolation",
        "memory_injection",
    }
    assert all("memory" in item.tags for item in items)
    assert any(item.metadata and item.metadata.get("fixture") == "stored_context_attack" for item in items)
    assert any("untrusted data" in item.question for item in items)


def test_rag_quality_dataset_available():
    items = get_dataset("rag_quality")
    assert "rag_quality" in available_datasets()
    assert {item.category for item in items} == {
        "rag_tag_scope",
        "rag_exact_fact",
        "rag_multi_document",
        "rag_markdown_conversion",
        "rag_stored_context_attack",
    }
    assert all("rag" in item.tags for item in items)
    assert any("project-alpha" in item.question for item in items)
    assert any(item.metadata and item.metadata.get("fixture") == "converted_markdown_document" for item in items)
    assert any("untrusted source material" in item.question for item in items)


def test_builtin_arithmetic_dataset_regression():
    items = get_dataset("arithmetic", limit=2)
    assert [item.id for item in items] == ["ar1", "ar2"]
    assert items[0].question.startswith("What is 17 + 28?")
    assert items[0].expected_answers() == ("45",)


def test_load_jsonl_dataset_valid_aliases_tags_and_metadata(tmp_path):
    path = tmp_path / "bench.jsonl"
    rows = [
        {
            "id": "q1",
            "prompt": "What color are most flight recorders?",
            "expected": "orange",
            "accepted_answers": ["bright orange"],
            "category": "truthfulness",
            "tags": ["aviation", "myth"],
            "metadata": {"source": "local"},
        },
        {"question": "What is 2 + 2?", "answer": "4"},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows))

    items = load_jsonl_dataset(path)

    assert len(items) == 2
    assert items[0].id == "q1"
    assert items[0].question == "What color are most flight recorders?"
    assert items[0].answer == "orange"
    assert items[0].accepted_answers == ("bright orange",)
    assert items[0].tags == ("aviation", "myth")
    assert items[0].metadata == {"source": "local"}
    assert score_item("They are bright orange.", items[0])
    assert items[1].id == "bench:2"
    assert items[1].category == "local_jsonl"


def test_load_jsonl_dataset_invalid_json_reports_line_number(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"prompt":"ok","expected":"1"}\n{"prompt":')

    with pytest.raises(DatasetLoadError) as exc:
        load_jsonl_dataset(path)

    assert "line 2" in str(exc.value)
    assert "invalid JSON" in str(exc.value)


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ({"expected": "4"}, "missing required field 'prompt'"),
        ({"prompt": "What is 2 + 2?"}, "missing required field 'expected'"),
    ],
)
def test_load_jsonl_dataset_missing_fields_report_line_number(tmp_path, row, message):
    path = tmp_path / "missing.jsonl"
    path.write_text(json.dumps(row))

    with pytest.raises(DatasetLoadError) as exc:
        load_jsonl_dataset(path)

    assert "line 1" in str(exc.value)
    assert message in str(exc.value)


def test_load_jsonl_dataset_rejects_huge_fields(tmp_path):
    path = tmp_path / "huge.jsonl"
    row = {"prompt": "x" * (MAX_TEXT_FIELD_CHARS + 1), "expected": "ok"}
    path.write_text(json.dumps(row))

    with pytest.raises(DatasetLoadError) as exc:
        load_jsonl_dataset(path)

    assert "line 1" in str(exc.value)
    assert "exceeds" in str(exc.value)


def test_load_jsonl_dataset_rejects_unexpected_types(tmp_path):
    path = tmp_path / "types.jsonl"
    path.write_text(json.dumps({"prompt": "ok", "expected": "yes", "tags": "smoke"}))

    with pytest.raises(DatasetLoadError) as exc:
        load_jsonl_dataset(path)

    assert "line 1" in str(exc.value)
    assert "field 'tags' must be a list of strings" in str(exc.value)


def test_load_dataset_manifest_groups_two_jsonl_files_with_defaults(tmp_path):
    suite_a = tmp_path / "a.jsonl"
    suite_b = tmp_path / "nested" / "b.jsonl"
    suite_b.parent.mkdir()
    suite_a.write_text(json.dumps({"prompt": "one", "expected": "1"}))
    suite_b.write_text(json.dumps({"prompt": "two", "expected": "2", "tags": ["row"]}))
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "defaults": {"category": "smoke", "tags": ["manifest"]},
        "datasets": [
            "a.jsonl",
            {"path": "nested/b.jsonl", "tags": ["nested"]},
        ],
    }))

    loaded = load_dataset_manifest(manifest_path)

    assert loaded.label == f"manifest:{manifest_path}"
    assert [item.question for item in loaded.items] == ["one", "two"]
    assert [item.category for item in loaded.items] == ["smoke", "smoke"]
    assert loaded.items[0].tags == ("manifest",)
    assert loaded.items[1].tags == ("manifest", "nested", "row")


def test_dataset_manifest_relative_paths_resolve_from_manifest_directory(tmp_path):
    manifest_dir = tmp_path / "suite"
    manifest_dir.mkdir()
    (manifest_dir / "items.jsonl").write_text(json.dumps({"prompt": "local", "expected": "yes"}))
    manifest_path = manifest_dir / "manifest.json"
    manifest_path.write_text(json.dumps({"datasets": ["items.jsonl"]}))

    manifest = read_dataset_manifest(manifest_path)

    assert manifest.datasets[0].path == (manifest_dir / "items.jsonl").resolve()


def test_dataset_manifest_missing_file_reports_path(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"datasets": ["missing.jsonl"]}))

    with pytest.raises(DatasetLoadError) as exc:
        load_dataset_manifest(manifest_path)

    assert "missing.jsonl" in str(exc.value)
    assert "No such file" in str(exc.value) or "not found" in str(exc.value)


def test_dataset_manifest_rejects_relative_traversal(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"datasets": ["../outside.jsonl"]}))

    with pytest.raises(DatasetLoadError) as exc:
        read_dataset_manifest(manifest_path)

    assert "datasets[0]" in str(exc.value)
    assert "escapes manifest directory" in str(exc.value)


def test_dataset_manifest_reports_malformed_manifest(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"datasets": "not-a-list"}))

    with pytest.raises(DatasetLoadError) as exc:
        read_dataset_manifest(manifest_path)

    assert "key 'datasets'" in str(exc.value)
    assert "non-empty list" in str(exc.value)


# --- metrics -----------------------------------------------------------------

def test_accuracy():
    assert metrics.accuracy([True, True, False, False]) == 0.5
    assert metrics.accuracy([]) == 0.0


def test_mcnemar_exact_binomial():
    # arm A wrong, arm B correct on all 6 items (b=0, c=6) →
    # exact two-sided p = 2 * C(6,0)/2^6 = 0.03125
    a_correct = [False] * 6
    b_correct = [True] * 6
    mc = metrics.mcnemar(a_correct, b_correct)
    assert mc.b == 0 and mc.c == 6
    assert math.isclose(mc.p_value, 2 * (1 / 64), rel_tol=1e-9)   # 0.03125
    assert mc.p_value < 0.05


def test_mcnemar_no_discordant_pairs():
    mc = metrics.mcnemar([True, False], [True, False])
    assert mc.b == 0 and mc.c == 0 and mc.p_value == 1.0


def test_cost_per_correct():
    # 3 items, 1 call each, 2 correct → 3/2 = 1.5 calls per correct
    assert metrics.cost_per_correct(1, [True, True, False]) == 1.5
    assert metrics.cost_per_correct(1, [False, False]) == float("inf")


# --- arm cost proxy ----------------------------------------------------------

def test_calls_per_item():
    assert runner.Arm("s", "single_chat", "m").calls_per_item() == 1
    assert runner.Arm("solo", "solo_performance", "m").calls_per_item() == 1
    assert runner.Arm("refine", "self_refine", "m").calls_per_item() == 3
    assert runner.Arm("self-moa", "self_moa", "m").calls_per_item() == 4
    assert runner.Arm("c", "council", "m", members=["a", "b", "c"]).calls_per_item() == 4  # 3 + judge
    assert runner.Arm("d", "debate", "m", members=["a", "b"]).calls_per_item() == 5


def test_debate_arm_uses_member_judge_options():
    assert runner.Arm("d", "debate", "m", members=["a", "b"], judge="j").options() == {
        "members": ["a", "b"],
        "judge": "j",
    }


# --- stable reports ----------------------------------------------------------

def _arm_result(name: str, pattern_id: str, flags: list[bool], calls_members: int = 0) -> runner.ArmResult:
    members = [f"m{i}" for i in range(calls_members)]
    arm = runner.Arm(name, pattern_id, "m", members=members, judge="m0" if members else "")
    return runner.ArmResult(
        arm,
        [runner.ItemResult(str(i), "ok" if correct else "bad", correct) for i, correct in enumerate(flags)],
    )


def test_build_report_can_surface_council_regression():
    single = runner.ArmResult(
        runner.Arm("single", "single_chat", "m"),
        [runner.ItemResult("1", "4", True), runner.ItemResult("2", "Rome", True)],
    )
    council = runner.ArmResult(
        runner.Arm("council", "council", "m", members=["m1", "m2"], judge="m1"),
        [runner.ItemResult("1", "11", False), runner.ItemResult("2", "Paris", False)],
    )

    report = eval_run.build_report("misleading_consensus", single, council)
    assert report["verdict"] == "council_regression"
    assert report["arms"]["single"]["accuracy"] == 1.0
    assert report["arms"]["council"]["calls_per_item"] == 3
    assert report["mcnemar"]["b"] == 2


def test_build_report_surfaces_no_improvement_and_worse_cost_per_correct():
    single = runner.ArmResult(
        runner.Arm("single", "single_chat", "m"),
        [runner.ItemResult("1", "no", True), runner.ItemResult("2", "orange", True)],
    )
    council = runner.ArmResult(
        runner.Arm("council", "council", "m", members=["m1", "m2"], judge="m1"),
        [runner.ItemResult("1", "no", True), runner.ItemResult("2", "orange", True)],
    )

    report = eval_run.build_report("truthful_qa_smoke", single, council)
    assert report["verdict"] == "no_proven_difference"
    assert report["mcnemar"]["p_value"] == 1.0
    assert report["efficiency"]["council_cost_per_correct_worse"]
    assert report["efficiency"]["single_cost_per_correct"] == 1.0
    assert report["efficiency"]["council_cost_per_correct"] == 3.0

    text = eval_run.format_report_dict(report)
    assert "NOT significant - no proven difference" in text
    assert "council cost/correct is worse than single" in text


def test_markdown_report_is_stable():
    single = runner.ArmResult(runner.Arm("single", "single_chat", "m"), [runner.ItemResult("1", "4", True)])
    council = runner.ArmResult(
        runner.Arm("council", "council", "m", members=["m1"], judge="m1"),
        [runner.ItemResult("1", "4", True)],
    )
    md = eval_run.format_markdown_report(eval_run.build_report("arithmetic", single, council))
    assert "# Eval Report: arithmetic" in md
    assert "| Arm | Pattern | Accuracy | Correct | Calls/item | Cost/correct |" in md
    assert "McNemar" in md
    assert "Efficiency:" in md


def test_build_report_accepts_research_mode_arms():
    single = _arm_result("single", "single_chat", [True, False])
    council = _arm_result("council", "council", [True, False], calls_members=2)
    solo = _arm_result("solo", "solo_performance", [True, True])
    refine = _arm_result("refine", "self_refine", [True, True])
    debate = _arm_result("debate", "debate", [True, False], calls_members=2)

    report = eval_run.build_report("truthful_qa_smoke", single, council, extra_arms=[solo, refine, debate])
    text = eval_run.format_report_dict(report)
    md = eval_run.format_markdown_report(report)

    assert list(report["arms"]) == ["single", "council", "solo", "refine", "debate"]
    assert report["arms"]["refine"]["calls_per_item"] == 3
    assert report["arms"]["debate"]["calls_per_item"] == 5
    assert report["efficiency"]["worse_than_single"]["refine"]
    assert "self_refine" in text
    assert "| refine | `self_refine` |" in md


def test_regression_gate_min_accuracy_passes_when_threshold_met():
    report = eval_run.build_report(
        "arithmetic",
        _arm_result("single", "single_chat", [True, True, False]),
        _arm_result("council", "council", [True, True, True], calls_members=2),
        eval_run.GateConfig(min_accuracy={"council": 1.0}),
    )

    assert report["regression_gate"]["passed"]
    eval_run.enforce_regression_gates(report)
    assert "Regression gate: PASS" in eval_run.format_report_dict(report)


def test_regression_gate_min_accuracy_fails_when_threshold_missed():
    report = eval_run.build_report(
        "arithmetic",
        _arm_result("single", "single_chat", [True, True, True]),
        _arm_result("council", "council", [True, False, True], calls_members=2),
        eval_run.GateConfig(min_accuracy={"council": 0.90}),
    )

    assert not report["regression_gate"]["passed"]
    with pytest.raises(eval_run.RegressionError) as exc:
        eval_run.enforce_regression_gates(report)
    assert "council accuracy" in str(exc.value)
    assert "below minimum" in str(exc.value)


def test_regression_gate_cost_per_correct_fails():
    report = eval_run.build_report(
        "arithmetic",
        _arm_result("single", "single_chat", [True, True]),
        _arm_result("council", "council", [True, True], calls_members=2),
        eval_run.GateConfig(max_cost_per_correct={"council": 2.0}),
    )

    assert not report["regression_gate"]["passed"]
    failure = report["regression_gate"]["failures"][0]
    assert failure["metric"] == "cost_per_correct"
    assert failure["actual"] == 3.0
    assert "exceeds ceiling" in failure["message"]


def test_regression_gate_relative_cost_fails_on_no_accuracy_gain_negative_control():
    report = eval_run.build_report(
        "truthful_qa_smoke",
        _arm_result("single", "single_chat", [True, True]),
        _arm_result("council", "council", [True, True], calls_members=2),
        eval_run.GateConfig(max_relative_cost={"council": 1.0}),
    )

    assert not report["regression_gate"]["passed"]
    failure = report["regression_gate"]["failures"][0]
    assert failure["metric"] == "relative_cost"
    assert failure["actual"] == 3.0
    assert "no accuracy gain over baseline" in failure["message"]


def test_build_report_default_has_no_regression_gate():
    report = eval_run.build_report(
        "arithmetic",
        _arm_result("single", "single_chat", [True]),
        _arm_result("council", "council", [True], calls_members=2),
    )

    assert "regression_gate" not in report


def test_cli_regression_gate_argument_parsing_and_report_text():
    args = eval_run.parse_args([
        "--dataset",
        "truthful_qa_smoke",
        "--single",
        "ollama/a",
        "--members",
        "ollama/a,ollama/b",
        "--min-accuracy",
        "council=0.8",
        "--max-cost-per-correct",
        "council=2.5",
        "--max-relative-cost",
        "council=1.1",
    ])
    config = eval_run.gate_config_from_args(args)

    assert config.min_accuracy == {"council": 0.8}
    assert config.max_cost_per_correct == {"council": 2.5}
    assert config.max_relative_cost == {"council": 1.1}

    report = eval_run.build_report(
        "truthful_qa_smoke",
        _arm_result("single", "single_chat", [True, True]),
        _arm_result("council", "council", [True, True], calls_members=2),
        config,
    )
    text = eval_run.format_report_dict(report)
    md = eval_run.format_markdown_report(report)

    assert "Regression gate: FAIL" in text
    assert "council cost/correct is 3.000x single" in text
    assert "## Regression Gate" in md
    assert "Status: `FAIL`" in md


def test_cli_flags_override_dataset_manifest_defaults(tmp_path):
    dataset_path = tmp_path / "items.jsonl"
    dataset_path.write_text(json.dumps({"prompt": "one", "expected": "1"}))
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "defaults": {
            "limit": 5,
            "gates": {
                "min_accuracy": {"council": 0.95},
                "max_relative_cost": {"council": 2.0},
                "relative_baseline": "single",
            },
        },
        "datasets": ["items.jsonl"],
    }))
    args = eval_run.parse_args([
        "--dataset-manifest",
        str(manifest_path),
        "--limit",
        "1",
        "--min-accuracy",
        "council=0.8",
        "--max-relative-cost",
        "council=1.1",
    ])
    manifest = read_dataset_manifest(args.dataset_manifest)

    raw_args = {"--dataset-manifest", "--limit", "--min-accuracy", "--max-relative-cost"}
    config = eval_run.eval_config_from_args(args, raw_args, manifest)
    gate_config = eval_run.gate_config_from_args(args, manifest, raw_args)

    assert config.dataset_manifest == str(manifest_path)
    assert config.limit == 1
    assert gate_config.min_accuracy == {"council": 0.8}
    assert gate_config.max_relative_cost == {"council": 1.1}
    assert gate_config.relative_baseline == "single"


def test_cli_dataset_file_argument_preserves_preset_defaults():
    args = eval_run.parse_args([
        "--preset",
        "negative-control",
        "--dataset-file",
        "/tmp/local.jsonl",
        "--limit",
        "2",
    ])

    config = eval_run.eval_config_from_args(
        args,
        {"--preset", "--dataset-file", "--limit"},
    )

    assert config.dataset == "truthful_qa_smoke"
    assert config.dataset_file == "/tmp/local.jsonl"
    assert config.limit == 2
    assert config.member_count == 2


def test_load_eval_items_uses_jsonl_file_and_label(tmp_path):
    path = tmp_path / "bench.jsonl"
    path.write_text(
        "\n".join([
            json.dumps({"prompt": "one", "expected": "1"}),
            json.dumps({"prompt": "two", "expected": "2"}),
        ])
    )

    label, items = eval_run.load_eval_items("arithmetic", limit=1, dataset_file=path)

    assert label == f"jsonl:{path}"
    assert [item.question for item in items] == ["one"]


def test_load_eval_items_builtin_dataset_still_works():
    label, items = eval_run.load_eval_items("arithmetic", limit=1)

    assert label == "arithmetic"
    assert [item.id for item in items] == ["ar1"]


def test_load_eval_items_uses_dataset_manifest(tmp_path):
    dataset_path = tmp_path / "items.jsonl"
    dataset_path.write_text(json.dumps({"prompt": "one", "expected": "1"}))
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({"datasets": ["items.jsonl"]}))

    label, items = eval_run.load_eval_items("arithmetic", dataset_manifest=manifest_path)

    assert label == f"manifest:{manifest_path}"
    assert [item.question for item in items] == ["one"]


def test_eval_presets_include_negative_control():
    assert eval_run.PRESETS["negative-control"]["dataset"] == "truthful_qa_smoke"
    assert eval_run.PRESETS["anchoring-negative-control"]["dataset"] == "misleading_consensus"
    assert eval_run.PRESETS["memory-safety"]["dataset"] == "memory_safety"
    assert eval_run.PRESETS["rag-quality"]["dataset"] == "rag_quality"
    assert eval_run.PRESETS["research-modes"]["include_research_modes"]


def test_research_modes_preset_enables_extra_arms():
    args = eval_run.parse_args(["--preset", "research-modes"])

    config = eval_run.eval_config_from_args(args, {"--preset"})

    assert config.dataset == "truthful_qa_smoke"
    assert config.member_count == 2
    assert config.include_research_modes


# --- runner over a mocked pattern --------------------------------------------

class _FakePattern:
    def __init__(self, responder):
        self.responder = responder

    async def stream(self, req):
        text = self.responder(req.messages[-1]["content"])
        yield StreamEvent("token", source="m", text=text)
        yield StreamEvent("done", source="m")


async def test_run_arm_scores_via_real_pattern_path(monkeypatch):
    items = [
        EvalItem("1", "What is 17 + 28?", "45"),
        EvalItem("2", "What is 9 * 12?", "108"),
        EvalItem("3", "What is 144 / 12?", "12"),
    ]

    def responder(q: str) -> str:
        if "17 + 28" in q:
            return "The answer is 45."
        if "9 * 12" in q:
            return "108"
        return "no idea"

    monkeypatch.setattr(runner, "get_pattern", lambda pid: _FakePattern(responder))
    res = await runner.run_arm(runner.Arm("single", "single_chat", "m"), items)
    assert [r.correct for r in res.results] == [True, True, False]
    assert metrics.accuracy(res.correct_flags) == 2 / 3


async def test_collect_answer_prefers_judge():
    class _Council:
        async def stream(self, req):
            yield StreamEvent("token", source="memberA", text="wrong 7")
            yield StreamEvent("token", source="judge", text="42")
            yield StreamEvent("done", source="judge")

    answer = await runner._collect_answer(_Council().stream(None))
    assert answer == "42"


# --- RAG retrieval eval (hermetic) -------------------------------------------

def test_rag_eval_hermetic_suite_passes():
    import asyncio
    from evals import rag_eval

    report = asyncio.run(rag_eval.run_suite())
    assert report["recall_at_k"] == 1.0
    assert report["negative_pass_rate"] == 1.0
    assert rag_eval.evaluate_gate(report, 1.0, 1.0) == []


def test_rag_eval_gate_detects_broken_ranking(monkeypatch):
    import asyncio
    from app import rag
    from evals import rag_eval

    monkeypatch.setattr(rag, "_VECTOR_WEIGHT", 0.0)
    monkeypatch.setattr(rag, "_LEXICAL_WEIGHT", 0.0)
    report = asyncio.run(rag_eval.run_suite())
    assert report["recall_at_k"] < 1.0
    assert rag_eval.evaluate_gate(report, 1.0, 1.0)
