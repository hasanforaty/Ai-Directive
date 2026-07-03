<!-- AI-DOC
covers: cli/**
directive: If you add a CLI command or change how it talks to the backend,
           update this file in the same change.
last-verified: 2026-07-03
-->

# aidir CLI

A standalone Typer CLI (`cli/`, its own `pyproject.toml`/`uv.lock`) that talks to
the running backend over HTTP — primarily the stateless `POST /api/complete`
endpoint, so it shares the model hub without its own model logic. It offers both
**one-shot commands** (for scripting) and an **interactive REPL** (the default).

## Modules
- **`backend.py`** — the single HTTP layer (`API`, `get_json`, `get_models`,
  `available_models`, `resolve_model`, `stream_events`, `context_preflight`,
  `context_compact`, gateway helpers for Connection Control route list/create,
  test, rotate, delete, and event reads, and the memory helpers for note/proposal
  list, search, add, delete, apply, and reject, including app/project memory
  scope fields, plus workflow helpers — `list_workflows`, `get_workflow`,
  `run_workflow`, `get_run`, `cancel_run` — and Knowledge/RAG helpers —
  `list_rag_documents`, `rag_ingest_text`, `rag_ingest_url`, `rag_ingest_file`
  (multipart, tags comma-joined into a form field), and `rag_search`). Raises
  `BackendError` (never exits) so the REPL can recover;
  the one-shot commands catch it and exit.
  `stream_events` parses the `/api/complete` SSE stream (fast connect timeout, no
  read timeout); the caller may raise `KeyboardInterrupt` to cancel mid-stream.
  Model resolution is intentionally provider-agnostic: exact id, label, and id
  suffix matching works for local ids, curated cloud ids, OpenRouter ids,
  imported custom-provider ids such as `custom/agentrouter/...`, and remote-node ids such as
  `remote/studio-mac/ollama/qwen2.5-coder:7b`.
- **`render.py`** — `render_stream(events, pattern)` drives a `rich.Live`: single
  chat is one streaming `Markdown`; **council** and **group** render each speaker's
  answer in its own colored `Panel` (council adds a judge below) — the per-`source`
  attribution the backend emits. It prints the backend's final usage event
  (exact provider tokens when present, `~tokens` estimate otherwise, plus
  input/output and duration) after successful streams. Returns
  `(final_text, canceled)`.
- **`commands.py`** — the `Session` dataclass + slash-command dispatch
  (`handle_command`), `@file` expansion (`expand_files`), and questionary-backed
  pickers (`configure_panel`, `configure_tools`, model select). It also owns the
  REPL `/memory` subcommands and per-session explicit memory recall/tags/scope.
  `detect_project_path()` walks upward from the current directory and prefers
  `.aidir/memory`, `.aidir`, then `.git` before falling back to cwd. Kept free of
  prompt-toolkit so it's pure and unit-tested.
- **`agent.py`** — runs an agent in the terminal: `POST /api/agent/run`, then
  polls `GET /api/agent/{sid}` and prints the growing `steps[]` append-only.
  Pauses on `await_approval`, first consulting the local approval policy, then
  asking (yes / no / always-allow-this-tool / always-deny-this-tool) and
  `POST …/approve`; Ctrl-C → `POST …/cancel`. Approval panels render a bounded
  Rich syntax-highlighted diff preview when a mutating action supplies a unified
  diff/patch payload, and render a synthetic new-content diff for `write_file`.
  Malformed, non-text, or absent diff data falls back to the compact argument
  summary. Used by `/agent` and `/team`; `resume_agent` polls a locally remembered
  `sid` without starting a new backend run.
- **`workflows.py`** — workflow-run-in-terminal: `run_workflow(wid, …)` calls
  `POST /api/workflows/{wid}/run`, then polls `GET /api/runs/{run_id}` and
  prints the growing `log[]` append-only (same style as `agent.py`); `watch_run`
  polls an existing run id without starting one. Ctrl-C cancels the run
  server-side via `POST /api/runs/{run_id}/cancel`. Terminal statuses are
  `ok`/`error`/`cancelled`; only `ok` yields exit code 0.
- **`approval_policy.py`** — small local JSON allow/ask/deny policy for repeated
  CLI approval prompts. Rules are keyed by action/tool name plus whether the CLI
  knows the run is workspace-scoped. Missing or corrupted files default to ask
  with a warning; writes use a lock file plus atomic replace. The path defaults
  to the platform config area (`XDG_CONFIG_HOME/aidir/approval-policy.json`,
  macOS Application Support, Windows `%APPDATA%`, or `~/.config/aidir`) and can
  be overridden with `AIDIR_APPROVAL_POLICY` for tests or scripts. Persisted
  allow is intentionally conservative: only known workspace-scoped built-in
  actions such as `write_file` and `run_command` can be auto-approved, and the
  CLI has a non-bypassable local deny check for obvious boundary-crossing writes
  and dangerous command strings.
- **`session_index.py`** — local JSON index for agent/team runs. It stores only
  resumability metadata (`sid`, created/updated time, prompt summary, mode,
  team/workspace/tools, and last known status); the backend remains the source of
  truth for steps and answers. The path defaults to the platform user-data area
  (`XDG_DATA_HOME/aidir/sessions.json`, macOS Application Support, Windows
  `%APPDATA%`, or `~/.local/share/aidir`) and can be overridden with
  `AIDIR_SESSION_INDEX` for tests or scripts. Writes use a lock file plus atomic
  replace; missing and corrupted JSON indexes are handled as empty with a warning,
  and the next successful write recreates valid JSON.
- **`tui.py`** — read-only local session dashboard for `aidir tui`. The current
  CLI dependency set does not include Textual, so the command renders a Rich
  fallback: recent sessions table, selected-session detail panel, and an empty
  state when no local index exists. `--refresh` attempts best-effort backend
  status reads in memory only; backend-offline errors are shown without starting,
  resuming, or mutating sessions.
- **`repl.py`** — the prompt-toolkit `PromptSession` loop + completer
  (`/commands` with `COMMAND_META` descriptions, model ids after `/model `,
  `@paths`). `complete_while_typing=True` pops the menu as you type (e.g. `/he`
  → `/help`); arrow keys select, Enter accepts. Input and streaming are
  sequential, so the loop is plain synchronous code.
- **`main.py`** — Typer app: the one-shot commands plus the REPL entrypoint.

## Commands (`cli/aidir/main.py`)
- **`aidir`** (no args) / **`aidir chat`** — the interactive REPL.
- **`aidir models`** — list available models (`GET /api/models`).
- **`aidir sessions`** — list recent locally remembered agent/team run ids.
- **`aidir tui`** — read-only local session dashboard over the same JSON index;
  `--sid <sid>` selects a detail panel, and `--refresh` best-effort checks
  current backend status without writing to the index. Because Textual is not a
  current CLI dependency, this is a Rich terminal dashboard and the full Textual
  TUI remains future work.
- **`aidir resume <sid>`** — poll a known local run id via `GET /api/agent/{sid}`
  without calling `POST /api/agent/run`.
- **`aidir approvals`** — list local approval policy rules.
- **`aidir approvals --reset`** — clear the local approval policy.
- **`aidir memory list/search/add/forget/proposals/apply/reject`** — manage
  Second Mind notes and reviewed proposals through the backend.
- **`aidir workflows list`** — list saved workflows (`GET /api/workflows`) with
  id, name, schedule (or `manual`), and step count (fetched per workflow via
  `GET /api/workflows/{wid}`).
- **`aidir workflows run <wid> [--allow-mutating-tools]`** — start a run
  (`POST /api/workflows/{wid}/run`) and watch step progress until it finishes.
  The backend rejects workflows with mutating tool steps unless
  `--allow-mutating-tools` is passed. Ctrl-C cancels the run; exit code is 0
  only when the run ends `ok`.
  Example: `aidir workflows run 3 --allow-mutating-tools`.
- **`aidir workflows watch <run_id>`** — poll an existing run
  (`GET /api/runs/{run_id}`) with the same append-only step rendering, without
  starting a new one.
- **`aidir rag list`** — list ingested Knowledge documents
  (`GET /api/rag/documents`) with chunk counts and tags, plus a warning line
  when `stale_documents` reports documents on a stale embedding scheme.
- **`aidir rag ingest (--text TEXT | --file PATH | --url URL) [--title T]
  [--tags a,b]`** — ingest a document into the Knowledge corpus. Text and URL
  go through `POST /api/rag/documents`; files upload as multipart via
  `POST /api/rag/files`. Exactly one source is required.
  Example: `aidir rag ingest --file notes.md --title "Release notes" --tags release,docs`.
- **`aidir rag search <query> [--k N] [--tags a,b]`** — search the corpus
  (`POST /api/rag/search`); prints ranked results with citation, score, and a
  text excerpt. Example: `aidir rag search "ZX-991" --k 5 --tags specs`.
- **`aidir gateway list`** — list Connection Control API gateway routes and
  exposed aliases without showing secret tokens.
- **`aidir gateway create <name> --alias <alias> --model <model_id>`** — create
  a chat gateway route and print its one-time token. Use `--api-style openai`,
  `anthropic`, or `both`; use `--route-type`, `--route-config '{...}'`, and
  `--limits '{...}'` for council/group/workflow or constrained routes.
- **`aidir gateway test <id> <prompt>`** — run a local Settings-style route test
  and print response, usage, and source summaries.
- **`aidir gateway events [--connection-id <id>] [--limit N]`** — show recent
  redacted gateway audit events without prompt bodies or tokens.
- **`aidir gateway snippet [id]`** — print OpenAI-compatible and
  Anthropic-compatible curl/base-URL examples for configured routes.
- **`aidir gateway claude-code <id> [--token <token>] [--run]`** — print or run
  Claude Code / Free Claude Code environment variables for an Anthropic-enabled
  gateway route. The token can also come from `AIDIR_GATEWAY_TOKEN`; the helper
  sets `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY`,
  `ANTHROPIC_MODEL`, and `ANTHROPIC_SMALL_FAST_MODEL`.
- **`aidir claude-code [--route <id>] [--token <token>] [--command "npx free-claude-code"]`** —
  friendly Claude Code / Free Claude Code launcher. It lists enabled
  Anthropic-compatible gateway routes when `--route` is omitted, asks for a
  gateway token when one is not provided, can rotate a fresh token with
  `--rotate-token`, warns when the selected route has web search/fetch enabled,
  then launches the command with the selected route alias.
- **`aidir gateway rotate <id>`** — rotate a route token and print the new
  one-time token.
- **`aidir gateway delete <id> [--yes]`** — delete/revoke a route.
- **`aidir ask <prompt>`** — one-shot question; `--model`, `--council`. Streams
  and prints the estimated token/duration usage line returned by `/api/complete`.
  `--memory` enables explicit Second Mind recall; repeat `--memory-tag` to scope
  recall. When a project marker (`.aidir/memory`, `.aidir`, or `.git`) is found
  from cwd upward, one-shot memory recall uses project scope automatically;
  otherwise it uses app memory. `--compact-now` runs a compaction pass before the request,
  `--compact-model <model_id>` chooses the summarizer, and
  `--allow-paid-compaction` is required before a paid compacting model is used.
- **`aidir edit <files...>`** — edit code via search/replace blocks
  (`parse_edits`), shown as colored diffs (`show_diff`), applied atomically
  (`apply_edit`) after a **git checkpoint** (`git_checkpoint`). Safe-by-default.

## REPL
Launch with `aidir`. Type a message to chat; the reply streams as live markdown.
`@path` inlines a file. `Ctrl-C` cancels the current reply/run (not the app);
`Ctrl-D` quits. History persists in `~/.aidir_history`; `$EDITOR` opens via
`Ctrl-X Ctrl-E`. Slash commands (all map to existing endpoints — no new
orchestration):

Chat:
- `/model [name]` — set the active model (no name → picker; tab-completes).
- `/models` — list available models.
- `/single`, `/solo`, `/refine`, `/council`, `/debate`, `/group` — how the next
  message is answered. Solo Performance and Self-Refine are single-model
  research modes; Debate uses members + judge like Council; Group models
  converse in turn via `CompleteBody.participants`.
- `/panel` (`/members`) — choose council/debate/group members, then the judge.
- `/memory on|off` — enable or disable explicit Second Mind recall for chat.
- `/memory app` — use app-wide memory for recall/list/search/add.
- `/memory project on [path]` / `/memory project off` — use project-scoped
  memory rooted at the detected project path, an explicit path, or app memory
  again when disabled.
- `/memory tags <a,b>` — restrict recall to selected memory tags.
- `/memory list|search|add|forget|proposals|apply|reject` — manage memory notes
  and reviewed proposals without leaving the REPL.
- `/context` — show the current prompt budget, model window, reserve, and trim
  warnings for the in-memory CLI conversation.
- `/compact [model_id]` — manually summarize older CLI turns now, optionally
  setting the compacting model for future turns.

Agent (Phase 2):
- `/agent <goal>` — run a ReAct agent: tools + step-by-step approval. Steps print
  as `▸ n action(args) — status` with thought/observation; sub-agents render inline.
- `/team <goal>` — run the planner→coder→reviewer team (forces a workspace).
- `/mode auto|approve` — `approve` pauses before each mutating tool (yes / no /
  always-allow-this-tool / always-deny-this-tool); when diff-like payloads are
  present, the approval prompt includes a capped syntax-highlighted diff preview.
  `always allow` persists an allow rule only when the action is safe to
  auto-approve under the known workspace boundary; `always deny` persists a deny
  rule for the same action/boundary. `auto` runs free (safe because the agent is
  sandboxed).
- `/workspace on|off` — give the agent a sandboxed build/run folder (write/run tools).
- `/tools` — pick which tools the agent may use (builtin + MCP, from `GET /api/tools`).
- `/sessions` — list recent agent/team runs remembered in the local JSON index.
- `/resume <sid>` — resume/poll a known run id without starting a new backend run.
  Unknown ids are rejected locally; backend-offline errors are shown without
  modifying the saved run metadata.
- `/approvals` / `/approvals reset` — inspect or clear the local approval policy
  without contacting the backend.

Session: `/status` (model · pattern · panel · agent config) · `/clear` · `/help` · `/quit`.

## Conventions
The CLI must not reimplement orchestration — route everything through the backend
(`/api/complete` for completions, `/api/models` for discovery, `/api/agent/*` for
agent runs, `/api/workflows/*` + `/api/runs/*` for workflow runs, `/api/rag/*`
for the Knowledge corpus). Add HTTP calls to `backend.py`, new slash commands to `commands.py`
(+ `COMMANDS` for completion), one-shot commands as Typer `@app.command()`s, and
local-only resumability metadata to `session_index.py`. Document new commands here.
Tests: `cd cli && uv run pytest` (pure logic — no backend/TTY needed).
