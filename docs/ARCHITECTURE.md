<!-- AI-DOC
covers: backend/app/**, frontend/src/**, the overall system
directive: This is the map. If you add a subsystem, a new top-level data flow,
           or change how the layers talk, update this file in the same change.
           For module-level detail, update the specific doc instead (see index).
last-verified: 2026-06-27
-->

# Architecture

## Layers

```
React + Vite (frontend/src)
      │  /api  (Vite dev proxy → :8000)
      ▼
FastAPI (backend/app/main.py)
      │
      ├── patterns/        interaction concepts (single_chat, council, group_chat, agent)
      ├── workflow.py      typed step pipeline (+ scheduler.py cron)
      ├── tools.py         shared tool registry (read/write/list/run_command)
      ├── skills.py        file-backed SKILL.md registry for agent guidance
      ├── sandbox.py       Docker isolation for agent-run code
      ├── structured.py    constrained-JSON reliability core
      ├── context.py       per-model history budgeting + rolling summary
      ├── registry.py      model id → LiteLLM kwargs (the model hub)
      ├── secret_store.py  env-keyed encryption for saved provider API keys
      └── providers/       ollama API + ollama.com library scraping
      │
      ▼
LiteLLM ──► Ollama (local)  +  OpenAI / Anthropic / Gemini (cloud)
      │
      ▼
SQLite (backend/app/data/app.db)  — see docs/DATA_MODEL.md
```

Planned: authenticated remote AI Directive nodes are designed in
[REMOTE_NODES.md](REMOTE_NODES.md). They extend the model hub as inference-only
remote providers while the initiating app keeps ownership of conversations,
context, workflows, agents, and workspaces.

## The core idea: a pattern is a plugin

Every interaction concept implements one interface (`patterns/base.py`):

- `ChatRequest(messages, model_id, options)` in,
- an async stream of `StreamEvent(type, source, text, data)` out
  (`type` ∈ token | done | error | status; `source` labels who produced it).

`POST /api/chat` looks up the pattern by `pattern_id`, builds the request, and
relays the event stream to the browser as SSE. **Because every pattern speaks
the same event shape, the API and frontend render new patterns for free** —
adding a concept is a new file in `patterns/` + one line in `patterns/__init__.py`,
never a refactor. See [docs/backend/patterns.md](backend/patterns.md).

## The reliability core

`structured.complete_json(model_id, instruction, input_data, output_schema)`
asks a model for JSON, validates it against a JSON Schema, and retries with the
error fed back on failure. This is what makes small local models dependable for:

- **workflow `ai` steps** (typed output piped to the next step), and
- **agent tool selection** (the `{thought, action, action_input}` decision).

Reuse it instead of parsing model text by hand. See
[docs/backend/core.md](backend/core.md).

## Two ways to do multi-step work

| | Workflow engine | Agent loop |
|---|---|---|
| Who decides the steps | the **user** wires them | the **model** decides |
| Shape | typed pipeline A→B→C | reason → act → observe loop |
| File | `workflow.py` | `patterns/agent.py` |
| Code execution | `code` step (subprocess or sandbox) | `run_command` tool (always sandboxed) |
| Docs | [workflow.md](backend/workflow.md) | [agent.md](backend/agent.md) |

Both share `tools.py` (the action space) and `structured.py` (reliability).
Agent runs can also load reviewed SKILL.md instruction packs through
`skills.py`; a skill adds focused guidance and can narrow, but never widen, the
agent's current tool set.

## Request flow — a chat turn (SSE)

1. Frontend `api.streamChat` POSTs to `/api/chat` with `conversation_id`,
   `model_id`, `content`, `pattern_id`, grounding flags, and memory controls.
2. `main.chat` persists the user message, builds history via `context.build`
   (budgeted to the model's window and the selected memory mode), and picks the
   pattern.
3. The pattern streams `StreamEvent`s; `main.event_stream` serializes each as an
   SSE `data:` frame and accumulates text per `source`.
4. On completion it persists the assistant message(s) (the judge's answer for
   council; each AI's turn for group chat).

## Request flow — an agent run (background + poll)

Agent and workflow runs can take minutes, so they don't block the request:

1. `POST /api/agent/run` (or `/api/workflows/{id}/run`) starts an `asyncio` task
   and returns the session/run record immediately.
2. The task consumes the pattern's events and writes progress to SQLite
   (`agent_sessions` / `workflow_runs`).
3. The frontend polls `GET /api/agent/{id}` (or `/api/runs/{id}`) ~every 1.5s to
   render live progress. Approve-mode agents pause at `await_approval` until
   `POST /api/agent/{id}/approve`.

## Persistence

One SQLite file, content-addressed Ollama models in a movable `./models` folder,
agent build/run workspaces under `./workspaces/<session id>`. Full schema in
[docs/DATA_MODEL.md](DATA_MODEL.md).

## Deployment

Local first-run: `python3 scripts/launch.py` installs missing app deps, starts
native Ollama when available, starts FastAPI + Vite, and opens the browser
without requiring Docker. Local dev: `./dev.sh` (Vite proxies `/api` to FastAPI,
and starts SearXNG when Docker is available). Docker: a multi-stage image builds
the React app and serves it + the API from one FastAPI origin; `docker-compose.yml`
bundles Ollama (GPU override for the RTX 4060). The agent sandbox needs Docker;
running the app itself in a container additionally needs the host docker socket
mounted (see README).
