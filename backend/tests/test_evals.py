"""Eval harness — scoring, stats, and the runner (mocked patterns, no models)."""

import math

from app.patterns import StreamEvent

from evals import metrics, runner
from evals import run as eval_run
from evals.datasets import EvalItem, available_datasets, get_dataset, normalize, score, score_item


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
    assert runner.Arm("c", "council", "m", members=["a", "b", "c"]).calls_per_item() == 4  # 3 + judge


# --- stable reports ----------------------------------------------------------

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
    assert "| Arm | Accuracy | Correct | Calls/item | Cost/correct |" in md
    assert "McNemar" in md
    assert "Efficiency:" in md


def test_eval_presets_include_negative_control():
    assert eval_run.PRESETS["negative-control"]["dataset"] == "truthful_qa_smoke"
    assert eval_run.PRESETS["anchoring-negative-control"]["dataset"] == "misleading_consensus"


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
