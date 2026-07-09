# AI Directive — guide for AI contributors

A local-first "AI hub": chat with many models (local via Ollama + cloud via
LiteLLM) through one window, plus richer interaction patterns (council, group
chat), a typed workflow engine, and an autonomous agent that runs code in a
Docker sandbox.

Stack: **FastAPI + LiteLLM + Ollama** (backend), **React + Vite** (frontend),
**SQLite** (storage), plus a **Typer CLI** (`cli/`). Orchestration is
hand-rolled async Python — deliberately readable, not a heavy framework.

## ⚠️ Prime directive: keep the docs in sync

The `docs/` tree explains every part of this codebase so that you (an AI) can
work on it safely. **These docs are a contract, not background reading:**

> When you change code, update the matching doc in the **same change**. Each doc
> declares the files it covers in an `AI-DOC` header (see below). If you edit a
> covered file, you MUST update that doc's affected sections and bump its
> `last-verified` date. If you add a new module/endpoint/table/component, add it
> to the right doc. If you can't tell which doc covers a file, check the index
> below or `docs/ARCHITECTURE.md`.

Every doc begins with a header like this — read it to know its scope:

```markdown
<!-- AI-DOC
covers: backend/app/patterns/*.py
directive: If you change any covered file, update THIS doc in the same change.
last-verified: 2026-06-23
-->
```

A PostToolUse hook reminds you which doc to update when you edit a covered area;
the reminder is a backstop, the directive above is the rule.

## Documentation index

| Doc | Read it when working on… |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | the big picture, request/data flow, the extension seams |
| [docs/ROADMAP.md](docs/ROADMAP.md) | active next-phase order, ownership, and cross-session coordination |
| [docs/GAP_AUDIT.md](docs/GAP_AUDIT.md) | cross-cutting logical gaps where docs/product behavior can mislead users |
| [docs/TRACKS.md](docs/TRACKS.md) | the improvement-track execution plan: what's done, ready-to-execute designs for what's next, and hard-won gotchas — read before continuing that program |
| [docs/SECOND_MIND.md](docs/SECOND_MIND.md) | long-term memory design, phases, safety rules, and UI/CLI expectations |
| [docs/DATA_MODEL.md](docs/DATA_MODEL.md) | anything touching `db.py` / the SQLite schema |
| [docs/API.md](docs/API.md) | adding/changing HTTP or SSE endpoints (`main.py`) |
| [docs/backend/core.md](docs/backend/core.md) | `main`, `config`, `registry`, `structured`, `context`, `catalog` |
| [docs/backend/patterns.md](docs/backend/patterns.md) | the `Pattern` interface + single/council/group/agent |
| [docs/backend/workflow.md](docs/backend/workflow.md) | the workflow engine + scheduler |
| [docs/backend/agent.md](docs/backend/agent.md) | the agent loop, tool registry, Docker sandbox, workspace |
| [docs/backend/providers.md](docs/backend/providers.md) | Ollama API + library scraping + ComfyUI voice runtime |
| [docs/backend/tts.md](docs/backend/tts.md) | voice (text-to-speech): the `/api/tts` seam, ComfyUI sidecar, workflow templates |
| [docs/backend/evals.md](docs/backend/evals.md) | the eval harness (`backend/evals/`) — prove-the-moat |
| [docs/frontend.md](docs/frontend.md) | the React app, API client, components |
| [docs/cli.md](docs/cli.md) | the `aidir` CLI |
| [docs/MAINTENANCE.md](docs/MAINTENANCE.md) | adding/updating dependencies, lockfiles, external services (Langfuse), Dependabot |
| [docs/STATUS.md](docs/STATUS.md) | historical knowledge dump (not auto-maintained) |

## Run / build / test

```bash
./dev.sh                       # backend :8000 + frontend :5173
# or separately:
cd backend  && uv run uvicorn app.main:app --port 8000 --reload
cd frontend && npm run dev
# Ollama (local models): /opt/homebrew/opt/ollama/bin/ollama serve
```

- **Frontend typecheck + build:** `cd frontend && npm run build` (runs `tsc -b`).
- **Backend tests:** `cd backend && uv run pytest` — pure logic + mocked-model
  agent control flow + a Docker sandbox smoke test (auto-skipped without Docker).
  Add tests here when you change `tools`, `structured`, the agent loop, or the
  sandbox.
- **Backend import check:** `cd backend && uv run python -c "import app.main"`.
- Also verify model-driven behavior by running the app against a real local
  model. The dev servers are often already running; re-check `GET /api/health`.

## Conventions

- **A "pattern" is a plugin.** New interaction concepts go in
  `backend/app/patterns/` implementing the `Pattern` interface and are
  registered in `patterns/__init__.py`. Don't restructure to add one.
- **`structured.complete_json` is the reliability core** — schema-constrain →
  validate → retry. Reuse it for any "model must return well-formed X" need
  (workflow steps, agent tool selection). Don't hand-roll JSON parsing.
- **All tools live in `tools.py`** (one registry shared by workflows + agent).
  Add a tool there, not inline.
- **Agent-written code is always sandboxed** (`sandbox.py`, Docker, no network).
  Never run model-produced code on the host.
- **Keep orchestration explicit and readable** — the owner is learning the
  patterns by reading them.
- **Commits:** do not add self-attribution / co-author trailers / AI mentions.
- When working with Claude/Anthropic models or the API, consult the `claude-api`
  reference rather than guessing model ids or limits.

## Working in parallel (lanes & worktrees)

Multiple sessions (human or AI) may work at once. To avoid collisions, stay in
your lane and isolate your checkout:

- For every independent feature, phase, bug fix, UI tweak, docs update, or
  hardening task that can be built/tested/used independently, create a separate
  git worktree and branch before editing code. Do not group unrelated fixes into
  one "stabilization" branch: if a change can be reverted, postponed, or
  rejected without breaking the others, it gets its own worktree. Implement and
  verify inside that worktree, then merge back to `main` only after it is green.
  Resolve conflicts during the merge, not by editing over another AI's active
  work in the main checkout.
- **Backend/feature lane** owns `backend/**`. It is the **sole editor of the
  API contract** — `frontend/src/api.ts` and `frontend/src/types.ts` — when a
  feature needs it.
- **UI lane** owns `frontend/src/components/**`, `frontend/src/index.css`, and
  `frontend/src/lib/**`. It may *read* `api.ts`/`types.ts` to consume existing
  endpoints but must **not** change the contract, and must not touch `backend/`.
- A *feature* is full-stack: the backend lane lands the endpoint + contract, then
  the UI lane renders it. "Pure UI" polish (styling, layout, a11y, legibility)
  is what runs truly in parallel.
- **Isolate with a git worktree + branch**, don't share the main working tree:
  `git worktree add ../ai-directive-<topic> -b <area>/<topic>`. Implement there,
  commit there, and let the owner merge. Don't push or merge to `main` unasked.
- **Clean up a worktree once its branch is merged.** A worktree is a temporary,
  isolated checkout — it has no further value after its commits land on `main`,
  and a stale one pins its branch, duplicates the repo on disk, and clutters
  `git worktree list`. After a merge, run `git worktree remove
  ../ai-directive-<topic> && git branch -d <area>/<topic>` (verify the worktree
  is clean first — `git worktree remove` refuses one with uncommitted changes).
  Do **not** remove a worktree whose work is unmerged or uncommitted.
- **Stage only the files in your lane.** Never stage another lane's edits or the
  gitignored planning files (`PROJECT_PLAN.md`, `RESEARCH_FINDINGS.md`).
