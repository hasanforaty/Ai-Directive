<!-- AI-DOC
covers: backend/evals/**
directive: If you change the eval datasets, runner, metrics, or report, update
           this doc in the same change and bump last-verified.
last-verified: 2026-06-28
-->

# Evaluation harness (`backend/evals/`)

Measures whether orchestration (council/group/team) actually beats a single
model — the "prove the moat" track. Self-contained package; it *reads* the real
`patterns/` code (so it measures the product, not a reimplementation) and edits
no existing module.

## Pieces
- **`datasets.py`** — `EvalItem(id, question, answer, category)` + `score()`
  (containment of the normalized gold answer in the prediction, so prose like
  "The answer is 45." still matches) + built-in exact-checkable datasets:
  `arithmetic` and the negative-control `misleading_consensus`. Real datasets
  (GSM8K, ARC-C…) plug in behind the same shape later.
- **`runner.py`** — an `Arm` (name, pattern_id, model_id, members/judge) with
  `options()` and a `calls_per_item()` cost proxy (single=1; council=members+1).
  `run_arm(arm, items)` drives `get_pattern(...).stream(req)`, collects the final
  answer (`judge` source for council, else the model's), and exact-scores it.
- **`metrics.py`** — `accuracy`; `mcnemar` (paired, **exact two-sided binomial**
  over discordant pairs — pure Python, no scipy); `cost_per_correct` (calls per
  correct answer).
- **`run.py`** — entrypoint: `cd backend && uv run python -m evals.run`
  (auto-picks local chat models; `--single/--members/--judge/--dataset/--limit`
  to override). `--preset local-smoke|negative-control|council-3` gives
  repeatable defaults; `--json-out` and `--markdown-out` write stable reports.
  `db.init_db()` first so registry can read the Ollama host. Prints accuracy,
  call cost, cost-per-correct, the single→council McNemar test, and a verdict.

## Principles (from Research R6)
- **Verifiable-first**: exact-checkable answers → no LLM judge in the loop.
- **Honest stats**: only claim a council win when it's BOTH more accurate AND
  McNemar-significant; always show the call-cost so a "win" bought purely with
  spend is visible.
- **Negative control**: `misleading_consensus` includes wrong drafts/votes/hints
  that must be ignored. This can surface council regressions from anchoring or
  over-weighted consensus, not just wins.

## Tests
`backend/tests/test_evals.py` — hermetic (mocked patterns, no models): scoring,
datasets, McNemar exactness, cost proxy, structured reports, and the runner over
a fake pattern. Run with the normal `uv run pytest`. A live run
(`python -m evals.run --preset local-smoke`) needs local Ollama.
