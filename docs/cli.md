<!-- AI-DOC
covers: cli/**
directive: If you add a CLI command or change how it talks to the backend,
           update this file in the same change.
last-verified: 2026-06-25
-->

# aidir CLI

A standalone Typer CLI (`cli/`, its own `pyproject.toml`/`uv.lock`) that talks to
the running backend over HTTP — primarily the stateless `POST /api/complete`
endpoint, so it shares the model hub without its own model logic. It offers both
**one-shot commands** (for scripting) and an **interactive REPL** (the default).

## Modules
- **`backend.py`** — the single HTTP layer (`API`, `get_json`, `get_models`,
  `available_models`, `resolve_model`, `stream_events`). Raises `BackendError`
  (never exits) so the REPL can recover; the one-shot commands catch it and exit.
  `stream_events` parses the `/api/complete` SSE stream (fast connect timeout, no
  read timeout); the caller may raise `KeyboardInterrupt` to cancel mid-stream.
- **`render.py`** — `render_stream(events, pattern)` drives a `rich.Live`: single
  chat is one streaming `Markdown`; **council** renders each member's answer in
  its own colored `Panel` with the judge below (the per-`source` attribution the
  backend already emits). Returns `(final_text, canceled)`.
- **`commands.py`** — the `Session` dataclass + slash-command dispatch
  (`handle_command`), `@file` expansion (`expand_files`), and questionary-backed
  pickers (`configure_panel`, model select). Kept free of prompt-toolkit so it's
  pure and unit-tested.
- **`repl.py`** — the prompt-toolkit `PromptSession` loop + completer
  (`/commands` with `COMMAND_META` descriptions, model ids after `/model `,
  `@paths`). `complete_while_typing=True` pops the menu as you type (e.g. `/he`
  → `/help`); arrow keys select, Enter accepts. Input and streaming are
  sequential, so the loop is plain synchronous code.
- **`main.py`** — Typer app: the one-shot commands plus the REPL entrypoint.

## Commands (`cli/aidir/main.py`)
- **`aidir`** (no args) / **`aidir chat`** — the interactive REPL.
- **`aidir models`** — list available models (`GET /api/models`).
- **`aidir ask <prompt>`** — one-shot question; `--model`, `--council`. Streams.
- **`aidir edit <files...>`** — edit code via search/replace blocks
  (`parse_edits`), shown as colored diffs (`show_diff`), applied atomically
  (`apply_edit`) after a **git checkpoint** (`git_checkpoint`). Safe-by-default.

## REPL (Phase 1)
Launch with `aidir`. Type a message to chat; the reply streams as live markdown.
`@path` inlines a file into the message. `Ctrl-C` cancels the current reply (not
the app); `Ctrl-D` quits. History persists in `~/.aidir_history`; `$EDITOR` opens
via `Ctrl-X Ctrl-E`. Slash commands (all map to existing endpoints — no new
orchestration):
- `/model [name]` — set the active model (no name → questionary picker; tab-completes).
- `/models` — list available models.
- `/single`, `/council` — how the next message is answered. **`/group`, `/team`
  are Phase 2** (need the `participants` field / agent poll loop) and don't switch yet.
- `/panel` (`/members`) — choose council members, then the judge (persisted in the session).
- `/status` — show model · pattern · panel · judge · turn count.
- `/clear` — drop the conversation buffer. `/help`, `/quit`.

## Conventions
The CLI must not reimplement orchestration — route everything through the backend
(`/api/complete` for completions, `/api/models` for discovery). Add HTTP calls to
`backend.py`, new slash commands to `commands.py` (+ `COMMANDS` for completion),
and one-shot commands as Typer `@app.command()`s. Document new commands here.
Tests: `cd cli && uv run pytest` (pure logic — no backend/TTY needed).
