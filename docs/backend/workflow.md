<!-- AI-DOC
covers: backend/app/workflow.py, scheduler.py
directive: If you add a step type, change the run log shape, or alter the
           scheduler, update this file in the same change.
last-verified: 2026-06-23
-->

# Workflow engine

A workflow is an ordered chain of typed steps; each step's JSON output is
validated against its `output_schema` and piped to the next, so every step
receives well-formed data. The user wires the steps (contrast the agent, which
decides its own — see [agent.md](agent.md)).

## Step types (`run_step` dispatch in workflow.py)
| type | what it does | config |
|---|---|---|
| `ai` | model call constrained to `output_schema` via `structured.complete_json`; `raw_text:true` returns plain `{text}` (for OCR/transcription) | `{model_id, instruction, images_from?, raw_text?}` |
| `council` | a panel + judge as one step (`_run_council`) | `{members, judge, instruction, images_from?}` |
| `tool` | a built-in tool from `tools.REGISTRY` (read_file/write_file/list_dir/…) | `{tool, params}` |
| `code` | user Python `def run(data)`: JSON in/out, 30s timeout. Sandboxed when `AIDIR_SANDBOX_CODE_STEP=1` and Docker is available, else subprocess (`_run_code` → `sandbox.run_python_step` or `_run_code_subprocess`) | `{source}` |
| `map` | run a sub-step once per item of a list, merging each source item into its result (`_run_map`) | `{over, step}` |
| `loop` | evaluator-optimizer: generate → judge → revise until approved or `max_rounds` (`_run_loop`); a `structured.complete_json` verdict (`_VERDICT_SCHEMA`) decides. Returns `{result, approved, rounds, feedback}` | `{model_id, instruction, criteria, judge?, max_rounds?, content_schema?}` |

Images: `images_from` is a dot-path into the step input resolved by
`_collect_images` → base64 data-URIs for vision models.

## Running (`run_workflow`)
Runs steps in order, stops at the first error. Each log entry is
`{label, type, input, output?, error?, status, started_at, duration}`; the
running step is logged (status `running`) before it executes so the UI shows a
live counter, then updated on completion. `on_progress(log)` is called after each
change — `main.run_workflow_now` uses it to write `db.update_run_log` for the
polling UI, and supports cancel via the `_run_tasks` task dict.

## Scheduling (`scheduler.py`)
APScheduler `AsyncIOScheduler`. `start()` registers a cron job per workflow that
has a `schedule`; `reschedule(wid)` keeps a single workflow's job in sync and is
called on create/edit/delete. Invalid cron strings are left manual-only.

## Adding a step type
1. Add a branch in `run_step` (and a helper if non-trivial).
2. If it produces side effects that belong in the shared action space, add it to
   `tools.py` instead and call it via the `tool` step.
3. Expose its config in the frontend step editor (`SubStepEditor.tsx` /
   `WorkflowsPage.tsx`) and add the type to `types.ts`.
4. Update this doc + the step list.
