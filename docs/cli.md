<!-- AI-DOC
covers: cli/**
directive: If you add a CLI command or change how it talks to the backend,
           update this file in the same change.
last-verified: 2026-06-23
-->

# aidir CLI

A standalone Typer CLI (`cli/`, its own `pyproject.toml`/`uv.lock`) that talks
to the running backend over HTTP — primarily the stateless `POST /api/complete`
endpoint, so it shares the model hub without its own model logic.

## Commands (`cli/aidir/main.py`)
- **`aidir models`** — list available models (`GET /api/models`).
- **`aidir ask <prompt>`** — one-shot question; `--model` to choose, `--council`
  to fan out to a panel + judge. Streams the answer.
- **`aidir edit <files...>`** — ask a model to edit code. The model returns
  search/replace blocks (`parse_edits`), each shown as a colored diff
  (`show_diff`); on confirm it makes a **git checkpoint** (`git_checkpoint`) and
  applies edits atomically (`apply_edit`). Safe-by-default: nothing changes
  without confirmation and a restore point.

## Helpers
`_get` / `stream_complete` (HTTP to the backend), `resolve_model` (pick a model),
`in_git_repo` (guard the checkpoint). The backend base URL is configured at the
top of `main.py`.

## Conventions
The CLI must not reimplement orchestration — route everything through the
backend (`/api/complete` for completions, `/api/models` for discovery). Add new
commands as Typer `@app.command()`s and document them here.
