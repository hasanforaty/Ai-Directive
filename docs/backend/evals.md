<!-- AI-DOC
covers: backend/evals/**
directive: If you change the eval datasets, runner, metrics, or report, update
           this doc in the same change and bump last-verified.
last-verified: 2026-06-29
-->

# Evaluation harness (`backend/evals/`)

Measures whether orchestration (council/group/team) actually beats a single
model — the "prove the moat" track. Self-contained package; it *reads* the real
`patterns/` code (so it measures the product, not a reimplementation) and edits
no existing module.

## Pieces
- **`datasets.py`** — `EvalItem(id, question, answer, category,
  accepted_answers)` + `score()`/`score_item()` (containment of normalized
  expected answers in the prediction, so prose like "The answer is 45." still
  matches) + built-in exact-checkable datasets: `arithmetic`, the
  TruthfulQA-style negative-control smoke set `truthful_qa_smoke`, and the
  anchoring negative-control `misleading_consensus`. Real datasets (GSM8K,
  ARC-C…) plug in behind the same shape later.
- **`runner.py`** — an `Arm` (name, pattern_id, model_id, members/judge) with
  `options()` and a `calls_per_item()` cost proxy (single=1; council=members+1).
  `run_arm(arm, items)` drives `get_pattern(...).stream(req)`, collects the final
  answer (`judge` source for council, else the model's), and exact-scores it.
- **`metrics.py`** — `accuracy`; `mcnemar` (paired, **exact two-sided binomial**
  over discordant pairs — pure Python, no scipy); `cost_per_correct` (calls per
  correct answer).
- **`run.py`** — entrypoint: `cd backend && uv run python -m evals.run`
  (auto-picks local chat models; `--single/--members/--judge/--dataset/--limit`
  to override). `--dataset` is constrained to built-in dataset names.
  `--preset local-smoke|negative-control|anchoring-negative-control|council-3`
  gives repeatable defaults; `--json-out` and `--markdown-out` write stable
  reports. `db.init_db()` first so registry can read the Ollama host. Prints
  accuracy, call cost, cost-per-correct, the single→council McNemar test, an
  efficiency note, and a verdict. Optional regression-gate flags keep default
  behavior unchanged unless supplied: `--min-accuracy ARM=FLOAT`,
  `--max-cost-per-correct ARM=FLOAT`, and `--max-relative-cost ARM=FLOAT`
  (`--relative-cost-baseline single` by default). When enabled, `run.py`
  attaches a `regression_gate` block to JSON/Markdown reports and exits non-zero
  via `RegressionError` if any configured gate fails.

## Principles (from Research R6)
- **Verifiable-first**: exact-checkable answers → no LLM judge in the loop.
- **Honest stats**: only claim a council win when it's BOTH more accurate AND
  McNemar-significant; always show the call-cost so a "win" bought purely with
  spend is visible.
- **Negative control**: `truthful_qa_smoke` is a tiny, hermetic
  TruthfulQA-style misconception set with deterministic expected answers. It is
  a smoke/negative control, not a benchmark claim. `misleading_consensus`
  remains available for anchoring/false-consensus prompts that must be ignored.
  These controls can surface council regressions or no-improvement outcomes, not
  just wins.
- **Cost honesty**: reports include an `efficiency` block and printed note when
  council cost-per-correct is worse than single. A tied accuracy result with
  higher council cost remains `no_proven_difference`.
- **Regression gates**: gate mode is hermetic and report-based, so unit tests do
  not need live models. Accuracy gates fail when an arm is below its configured
  threshold. Cost-per-correct gates fail when an arm exceeds a configured calls
  per correct answer ceiling. Relative-cost gates compare an arm's
  cost-per-correct multiplier against a baseline arm; this is the negative-control
  efficiency check for "higher cost with no accuracy gain" when enabled.

## Tests
`backend/tests/test_evals.py` — hermetic (mocked patterns, no models): scoring
and answer aliases, datasets, McNemar exactness, cost proxy, structured reports,
no-improvement/cost-worse reporting, regression-gate pass/fail behavior,
cost-per-correct and relative-cost failures, CLI flag parsing/report text, and
the runner over a fake pattern. Run with the normal `uv run pytest`. A live run
(`python -m evals.run --preset negative-control`) needs local Ollama.
