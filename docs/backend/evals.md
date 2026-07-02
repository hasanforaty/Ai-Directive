<!-- AI-DOC
covers: backend/evals/**
directive: If you change the eval datasets, runner, metrics, or report, update
           this doc in the same change and bump last-verified.
last-verified: 2026-07-03
-->

# Evaluation harness (`backend/evals/`)

Measures whether orchestration modes actually beat a single model — the "prove
the moat" track. Self-contained package; it *reads* the real `patterns/` code
(so it measures the product, not a reimplementation) and edits no existing
module.

## Pieces
- **`datasets.py`** — `EvalItem(id, question, answer, category,
  accepted_answers, tags, metadata)` + `score()`/`score_item()` (containment of
  normalized expected answers in the prediction, so prose like "The answer is
  45." still matches) + built-in exact-checkable datasets: `arithmetic`, the
  TruthfulQA-style negative-control smoke set `truthful_qa_smoke`, and the
  anchoring negative-control `misleading_consensus`. `memory_safety` covers
  Second Mind recall-on/off, project isolation, and stored-context attack checks;
  `rag_quality` covers Knowledge tag scope, exact-string facts, multi-document
  disambiguation, converted Markdown content, and retrieved-context injection
  safety. `load_jsonl_dataset()` adds local JSONL benchmark plugs behind the
  same shape with no network downloads. `read_dataset_manifest()`/
  `load_dataset_manifest()` group one or more local
  JSONL files behind a JSON manifest, applying default category/tags/limit/gate
  settings.
- **`runner.py`** — an `Arm` (name, pattern_id, model_id, members/judge) with
  `options()` and a `calls_per_item()` cost proxy (single=1, solo=1,
  self-refine=3, self-MoA=4, council=members+1, debate=members*2+judge).
  `run_arm(arm, items)` drives `get_pattern(...).stream(req)`, collects the
  final answer (`judge` source for council/debate, else the model's), and
  exact-scores it.
- **`metrics.py`** — `accuracy`; `mcnemar` (paired, **exact two-sided binomial**
  over discordant pairs — pure Python, no scipy); `cost_per_correct` (calls per
  correct answer).
- **`run.py`** — entrypoint: `cd backend && uv run python -m evals.run`
  (auto-picks local chat models; `--single/--members/--judge/--dataset/--limit`
  to override). `--dataset` is constrained to built-in dataset names.
  `--dataset-file path/to/file.jsonl` loads a local JSONL file instead while
  preserving preset defaults for limit/member count and all regression-gate
  flags. `--dataset-manifest path/to/manifest.json` loads multiple local JSONL
  suites from one manifest; it is mutually exclusive with `--dataset-file`.
  `--preset local-smoke|negative-control|anchoring-negative-control|memory-safety|rag-quality|council-3|research-modes`
  gives repeatable defaults; `--include-research-modes` or the `research-modes`
  preset adds `solo_performance`, `self_refine`, and `debate` arms beside the
  default single+council comparison. `--json-out` and `--markdown-out` write
  stable reports. `db.init_db()` first so registry can read the Ollama host.
  Prints accuracy, call cost, cost-per-correct, the single→council McNemar test,
  an efficiency note, and a verdict. Optional regression-gate flags keep default
  behavior unchanged unless supplied: `--min-accuracy ARM=FLOAT`,
  `--max-cost-per-correct ARM=FLOAT`, and `--max-relative-cost ARM=FLOAT`
  (`--relative-cost-baseline single` by default). When enabled, `run.py`
  attaches a `regression_gate` block to JSON/Markdown reports and exits non-zero
  via `RegressionError` if any configured gate fails.

## Local JSONL schema
Each non-blank line must be one JSON object. Required fields:
- `prompt` (or `question`) — string prompt sent to the pattern.
- `expected` (or `answer`) — canonical deterministic answer.

Optional fields:
- `id` — stable string id; defaults to `<filename-stem>:<line-number>`.
- `accepted_answers` — list of accepted-answer aliases, scored
  deterministically alongside `expected`.
- `category` — string category; defaults to `local_jsonl`.
- `tags` — list of string tags for later slicing/reporting.
- `metadata` — object with dataset-specific provenance or benchmark fields.

Validation is deliberately strict and local: no downloads, no external harness,
and no dependency on `lm-evaluation-harness`. Errors include the file path and
line number for invalid JSON, missing prompt/answer, wrong field types, and text
fields over 20,000 characters. Blank lines are ignored; an empty file is an
error.

## Dataset manifest schema
Manifests are JSON files. YAML is intentionally not part of the harness contract
even though other project dependencies may know how to parse it.

```json
{
  "defaults": {
    "category": "local_manifest",
    "tags": ["smoke"],
    "limit": 20,
    "gates": {
      "min_accuracy": {"single": 0.8, "council": 0.8},
      "max_cost_per_correct": {"council": 4.0},
      "max_relative_cost": {"council": 2.0},
      "relative_baseline": "single"
    }
  },
  "datasets": [
    "suite-a.jsonl",
    {"path": "nested/suite-b.jsonl", "category": "truthfulness", "tags": ["myths"]}
  ]
}
```

`datasets` must be a non-empty list of `.jsonl` paths or objects with a `path`.
Relative paths resolve from the manifest directory and are rejected if `..` or a
symlink would escape that directory. Absolute paths are allowed because the user
spelled the full path explicitly. Manifest default `category` applies only when
a JSONL row has no `category`; manifest and dataset-entry `tags` are prepended to
row tags. Manifest `limit` caps the combined item list unless `--limit` is
passed. Manifest gate defaults become the base `GateConfig`; CLI gate flags such
as `--min-accuracy council=0.9` override matching manifest defaults.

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
  higher council cost remains `no_proven_difference`. When research-mode arms
  are included, the report also includes a per-arm `cost_per_correct_by_arm` map
  and a `worse_than_single` map so Solo/Self-Refine/Debate cannot hide their
  extra call cost.
- **Regression gates**: gate mode is hermetic and report-based, so unit tests do
  not need live models. Accuracy gates fail when an arm is below its configured
  threshold. Cost-per-correct gates fail when an arm exceeds a configured calls
  per correct answer ceiling. Relative-cost gates compare an arm's
  cost-per-correct multiplier against a baseline arm; this is the negative-control
  efficiency check for "higher cost with no accuracy gain" when enabled.

## Tests
`backend/tests/test_evals.py` — hermetic (mocked patterns, no models): scoring
and answer aliases, built-in datasets, local JSONL loading/validation, metadata
and tags, dataset manifest loading/path safety/defaults, McNemar exactness, cost
proxy, structured reports, no-improvement/cost-worse reporting, regression-gate
pass/fail behavior, cost-per-correct and relative-cost failures, CLI flag
parsing/report text, research-mode preset/report coverage, and the runner over a
fake pattern. Run with the normal `uv run pytest`. A live run (`python -m
evals.run --preset research-modes`) needs local Ollama.

## RAG retrieval eval (`rag_eval.py`)

A separate, self-contained suite guarding the retrieval stack (hybrid weights,
candidate narrowing, scheme handling, tag scoping, follow-up rewriting):
`uv run python -m evals.rag_eval`. **Hermetic by default** — a deterministic
crc32 bag-of-words embedder replaces Ollama and the follow-up rewrite uses a
canned model double, so a failure means retrieval *logic* changed. `--live`
uses real embeddings (plus `--rewrite-model` for a real rewrite); the negative
score ceiling is hermetic-calibrated, so relax `--min-negative` in live runs.
Metrics: recall@k, MRR, negative-control pass rate. `--min-recall`/
`--min-negative` gate the exit code for CI. Covered by hermetic tests in
`tests/test_evals.py` including a broken-ranking detection check.
