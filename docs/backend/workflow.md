<!-- AI-DOC
covers: backend/app/workflow.py, scheduler.py
directive: If you add a step type, change the run log shape, or alter the
           scheduler, update this file in the same change.
last-verified: 2026-07-03
-->

# Workflow engine

A workflow is an ordered chain of typed steps. A step may declare an
`input_schema` as reviewable contract metadata, and each step's JSON output is
validated against its `output_schema` and piped to the next, so every enforced
handoff receives well-formed data. The user wires the steps (contrast the agent,
which decides its own — see [agent.md](agent.md)).

## Step types (`run_step` dispatch in workflow.py)
| type | what it does | config |
|---|---|---|
| `ai` | model call constrained to `output_schema` via `structured.complete_json`; `raw_text:true` returns plain `{text}` (for OCR/transcription) | `{model_id, instruction, images_from?, raw_text?}` |
| `council` | a panel + judge as one step (`_run_council`) | `{members, judge, instruction, images_from?}` |
| `tool` | a built-in tool from `tools.REGISTRY` (read_file/write_file/list_dir/…). Tools with `mutates:true` are blocked unless the run explicitly trusts mutation, or a scheduled run sees `trust_mutation:true` on the step config. | `{tool, params, trust_mutation?}` |
| `code` | Python `def run(data)`: JSON in/out, 30s timeout. Sandboxed when `AIDIR_SANDBOX_CODE_STEP=1` and Docker is available, else host subprocess for user-authored code. AI-planned code is tagged and blocked from host fallback unless the run explicitly allows it (`_run_code` → cancellable `sandbox.run_python_step_async` or `_run_code_subprocess`) | `{source, generated_by?}` |
| `map` | run a sub-step once per item of a list, merging each source item into its result (`_run_map`) | `{over, step}` |
| `loop` | evaluator-optimizer: generate → judge → revise until approved or `max_rounds` (`_run_loop`); a `structured.complete_json` verdict (`_VERDICT_SCHEMA`) decides. Returns `{result, approved, rounds, feedback}` | `{model_id, instruction, criteria, judge?, max_rounds?, content_schema?}` |

Images: `images_from` is a dot-path into the step input resolved by
`_collect_images` → base64 data-URIs for vision models.

Direct workflow model calls use `model_runtime.acompletion`, so `ai`, `council`,
`loop`, and raw-text model steps can use normal local/cloud ids or remote ids of
the form `remote/<node_slug>/<node_model_id>`. The controller still owns the run
log, schema validation, tools, code execution, and cancellation state.

## Running (`run_workflow`)
Runs steps in order, stops at the first error. Each log entry is
`{label, type, input, output?, error?, status, started_at, duration, usage?}`;
the running step is logged (status `running`) before it executes so the UI shows
a live counter, then updated on completion. Model-bearing steps (`ai`, `council`,
`loop`, and maps over those sub-step types) receive estimated token usage based
on the instruction/config/input/output payloads; code/tool steps do not. The DB
accessors roll those per-step entries into a run-level `usage` summary for
history and detail views. `initial_data` can seed the first step input; normal
UI/background runs leave it as `None`, while Connection Control workflow routes
use it to map an external provider-compatible prompt into a reviewed workflow.
`on_progress(log)` is called after each change — `main.run_workflow_now` uses it
to write `db.update_run_log` for the polling UI, and supports cancel via the
`_run_tasks` task dict. Cancellation now propagates into workflow `code` steps:
host subprocesses are started in their own process group and terminated on
cancel, and sandboxed Docker runs use named containers that are killed on
cancel/timeout. Tool steps use `tools.run_tool`; built-in `run_command` also
takes the cancellable sandbox path.

Workflow code posture is exposed through `code_safety_status()` and
`GET /api/workflows/safety`. If the sandbox is inactive, user-authored `code`
steps still use the existing host subprocess fallback, but code steps marked
`generated_by: "ai_planner"` fail closed unless the caller passes
`allow_host_generated_code=true` for that run. Mutating `tool` steps are also
fail-closed: `/api/workflows/{id}/run` rejects them unless the caller passes
`allow_mutating_tools=true`, and `run_step` enforces the same guard for nested
`map` sub-steps. The Workflows UI shows the sandbox status and requires an
explicit per-run confirmation before sending these overrides.

## Scheduling (`scheduler.py`)
APScheduler `AsyncIOScheduler`. `start()` registers a cron job per workflow that
has a `schedule`; `reschedule(wid)` keeps a single workflow's job in sync and is
called on create/edit/delete. Invalid cron strings are left manual-only. Jobs
are **rebuilt from the workflows table on every `start()`**, so no persistent
jobstore is needed; instead `job_defaults` make firing robust — `coalesce`
(collapse runs missed while the app was down into one), `max_instances=1` (a long
workflow won't double-fire), `misfire_grace_time=3600`.
Scheduled runs do not have a human confirmation at launch time. They call the
engine with `allow_trusted_mutating_tools=true`, so mutating tool steps run only
when the saved step config includes `trust_mutation:true`; otherwise the run
records an error and stops before executing the mutation.

## Planner (`planner.py`) — the agent builds workflows
`plan_workflow(goal, model_id, model_ids)` turns a plain-English goal into a
runnable workflow draft (`{name, steps}`) via `structured.complete_json` against
`WORKFLOW_SCHEMA`, then `_normalize` makes it safe to run: snaps model ids to
ones that actually exist, drops unknown step types / tools, normalizes
misplaced `config.input_schema` / `config.output_schema` into top-level step
contracts, fills labels + council judge, tags AI-generated top-level and nested
`map` `code` steps with `generated_by: "ai_planner"`, and repairs (re-prompts)
if no usable steps come back. The planner prompt prefers `input_schema` and
`output_schema` for every step where the shape is knowable. Exposed at
`POST /api/workflows/plan` — it returns the draft only; the user reviews it in
the editor and runs it with the normal engine (we never auto-execute a generated
plan). "Plan with the agent, run with the engine."

## Adding a step type
1. Add a branch in `run_step` (and a helper if non-trivial).
2. If it produces side effects that belong in the shared action space, add it to
   `tools.py` instead and call it via the `tool` step.
3. Expose its config in the frontend step editor (`SubStepEditor.tsx` /
   `WorkflowsPage.tsx`) and add the type to `types.ts`.
4. Update this doc + the step list.

## Starter templates (`workflow_templates.py`)

Curated saved-workflow definitions (`web-page-brief`, `daily-web-digest`,
`knowledge-answer`) exposed via `GET /api/workflows/templates` and installed
as normal editable workflows via `POST .../templates/{id}/install`. Templates
use only **read-only registered tools** (never trips the mutating-tool trust
gate) and carry the `__AUTO_MODEL__` placeholder, resolved at install to the
first available local chat model so they work on any machine. Tool params are
static by engine design — users edit the URL/query after installing. Tests in
`tests/test_workflow_templates.py` enforce the read-only rule and resolution.
