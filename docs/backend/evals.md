<!-- AI-DOC
covers: backend/evals/**
directive: If you change the eval datasets, runner, metrics, or report, update
           this doc in the same change and bump last-verified.
last-verified: 2026-06-27
-->

# Evaluation harness (`backend/evals/`)

Measures whether orchestration (council/group/team) actually beats a single
model — the "prove the moat" track. Self-contained package; it *reads* the real
`patterns/` code (so it measures the product, not a reimplementation) and edits
no existing module.

## Pieces
- **`datasets.py`** — `EvalItem(id, question, answer, category)` + `score()`
  (containment of the normalized gold answer in the prediction, so prose like
  "The answer is 45." still matches) + a built-in **verifiable** `arithmetic`
  set. `get_dataset(name, limit)`. Real datasets (GSM8K, ARC-C…) plug in behind
  the same shape later.
- **`runner.py`** — an `Arm` (name, pattern_id, model_id, members/judge) with
  `options()` and a `calls_per_item()` cost proxy (single=1; council=members+1).
  `run_arm(arm, items)` drives `get_pattern(...).stream(req)`, collects the final
  answer (`judge` source for council, else the model's), and exact-scores it.
- **`metrics.py`** — `accuracy`; `mcnemar` (paired, **exact two-sided binomial**
  over discordant pairs — pure Python, no scipy); `cost_per_correct` (calls per
  correct answer).
- **`run.py`** — entrypoint: `cd backend && uv run python -m evals.run`
  (auto-picks local chat models; `--single/--members/--judge/--dataset/--limit`
  to override). `db.init_db()` first so registry can read the Ollama host. Prints
  accuracy, call cost, cost-per-correct, and the single→council McNemar test.

## Principles (from Research R6)
- **Verifiable-first**: exact-checkable answers → no LLM judge in the loop.
- **Honest stats**: only claim a council win when it's BOTH more accurate AND
  McNemar-significant; always show the call-cost so a "win" bought purely with
  spend is visible.
- **Negative control (TODO)**: add a TruthfulQA-style set where multi-agent can
  score *below* single — the harness must be able to report a regression, not
  just confirm wins. Do not auto-claim a moat from the verifiable set alone.

## Tests
`backend/tests/test_evals.py` — hermetic (mocked patterns, no models): scoring,
McNemar exactness, cost proxy, and the runner over a fake pattern. Run with the
normal `uv run pytest`. A live run (`python -m evals.run`) needs local Ollama.
