<!-- AI-DOC
covers: backend/app/**, frontend/src/**, the overall system
directive: This is the map. If you add a subsystem, a new top-level data flow,
           or change how the layers talk, update this file in the same change.
           For module-level detail, update the specific doc instead (see index).
last-verified: 2026-07-09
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
      ├── workflow.py      typed step pipeline (+ scheduler.py cron, cancellable code steps)
      ├── tools.py         shared tool registry (builtin + MCP, async run_command)
      ├── skills.py        file-backed SKILL.md registry for agent guidance
      ├── sandbox.py       cancellable Docker isolation for agent/workflow code
      ├── structured.py    constrained-JSON reliability core
      ├── grounding.py     Docs/Web context assembly for Chat/Council/Group
      ├── rag.py           local Knowledge ingestion + retrieval
      ├── memory.py        file-backed Second Mind notes + recall index
      ├── context.py       per-model history budgeting + memory controls
      ├── registry.py      local/cloud/custom/remote model hub → LiteLLM kwargs
      ├── provider_profiles.py  declarative OpenAI-compatible provider JSON
      ├── remote_nodes.py  authenticated LAN/server model routes
      ├── mcp_client.py    external MCP tool discovery and calls
      ├── diagnostics.py   first-run/dev service health status
      ├── secret_store.py  env-keyed encryption for saved provider API keys
      ├── tts.py           voice (text-to-speech): a separate modality via a local ComfyUI sidecar
      └── providers/       Ollama, OpenRouter, Hugging Face, library scraping, ComfyUI (voice)
      │
      ▼
LiteLLM ──► Ollama local/cloud + OpenAI/Anthropic/Gemini + OpenRouter/custom profiles
      │
      ├── Remote AI Directive nodes (model inference only)
      ├── SearXNG / web fetch (grounding)
      └── MCP stdio servers (tools, unsandboxed host processes)
      │
      ▼
SQLite (conversations, messages, workflows/runs, agent sessions, Knowledge,
Second Mind derived indexes, settings)
```

Authenticated remote AI Directive nodes are implemented as inference-only model
routes. The initiating app keeps ownership of conversations, context, workflows,
agents, Knowledge, and workspaces; remote nodes only receive the model request
for the selected remote model. See [REMOTE_NODES.md](REMOTE_NODES.md).

Second Mind memory is implemented from the design in
[SECOND_MIND.md](SECOND_MIND.md): Markdown note files are the source of truth,
SQLite stores derived indexes/audit rows, and recalled notes enter prompts only
as visible, untrusted context.

Connection Control API gateway routes let external provider-compatible clients
call AI Directive without learning the internal provider or orchestration. A
stored route maps one hashed bearer token and exposed alias to `chat`,
`council`, `group`, `workflow`, or `tts`; route config can opt into Knowledge
tags, Second Mind memory, web search/fetch, and limits. The compatibility
endpoints return OpenAI-style `/v1/chat/completions`, Anthropic-style
`/v1/messages`, or OpenAI-style `/v1/audio/speech` audio (for `tts` routes)
while gateway audit rows store only redacted status, latency, usage,
and source summaries.

Voice (text-to-speech) is a **separate modality**: a TTS model returns audio,
not tokens, so it lives off the SSE token contract in `tts.py`, reached by
`/api/tts` and backed by a swappable runtime (a local ComfyUI + ComfyUI-Qwen-TTS
sidecar today; a hosted API slot reserved). Off by default. See
[docs/backend/tts.md](backend/tts.md).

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

- **workflow `ai` steps** (typed output piped to the next step; AI-planned
  workflows prefer explicit input/output schemas), and
- **agent tool selection** (the `{thought, action, action_input}` decision).

Reuse it instead of parsing model text by hand. See
[docs/backend/core.md](backend/core.md).

## Two ways to do multi-step work

| | Workflow engine | Agent loop |
|---|---|---|
| Who decides the steps | the **user** wires them | the **model** decides |
| Shape | typed pipeline A→B→C | reason → act → observe loop |
| File | `workflow.py` | `patterns/agent.py` |
| Code execution | `code` step (cancellable subprocess or sandbox) | `run_command` tool (cancellable sandbox) |
| Docs | [workflow.md](backend/workflow.md) | [agent.md](backend/agent.md) |

Both share `tools.py` (the action space) and `structured.py` (reliability).
Agent runs can also load reviewed SKILL.md instruction packs through
`skills.py`; a skill adds focused guidance and can narrow, but never widen, the
agent's current tool set.

External MCP servers register into the same tool registry as `mcp__*` tools.
They are managed from Settings, install disabled by default, and run as
unsandboxed host stdio processes only after explicit user trust/enablement.

## Request flow — a chat turn (SSE)

1. Frontend `api.streamChat` POSTs to `/api/chat` with `conversation_id`,
   `model_id`, `content`, `pattern_id`, grounding flags, and memory controls.
2. `main.chat` persists the user message, builds history via `context.build`
   (budgeted to the model's window and the selected memory mode), and picks the
   pattern.
3. If Docs/Web grounding is enabled, `grounding.py` fetches a shared context
   block from Knowledge (`rag.py`) and/or SearXNG/web fetch, emits source chips,
   and fails closed when web grounding was requested but no usable source exists.
4. The pattern streams `StreamEvent`s; `main.event_stream` serializes each as an
   SSE `data:` frame and accumulates text per `source`.
5. On completion it persists the assistant message(s), source metadata, and
   usage telemetry (provider exact tokens when available, estimates otherwise).
   Council persists the judge answer; Group persists every participant reply.

## Request flow — an agent run (background + poll)

Agent and workflow runs can take minutes, so they don't block the request:

1. `POST /api/agent/run` (or `/api/workflows/{id}/run`) starts an `asyncio` task
   and returns the session/run record immediately.
2. The task consumes the pattern's events and writes progress to SQLite
   (`agent_sessions` / `workflow_runs`).
3. The frontend polls `GET /api/agent/{id}` (or `/api/runs/{id}`) ~every 1.5s to
   render live progress. Approve-mode agents pause at `await_approval` until
   `POST /api/agent/{id}/approve`.
4. Cancellation marks the record cancelled and now terminates active workflow
   code subprocesses or sandboxed `run_command` containers best-effort.

## Request flow — Connection Control gateway

1. An external app calls `/v1/models`, `/v1/chat/completions`, `/v1/messages`, or
   `/v1/audio/speech` (`tts` routes) with a gateway token and exposed model alias.
2. `gateway.py` verifies the PBKDF2 token hash, enabled flag, API style, and
   alias; plaintext tokens are only shown during create/rotation.
3. `main.py` enforces route limits, converts provider-style messages into AI
   Directive messages, and runs the configured `chat`, `council`, `group`, or
   `workflow` route.
4. Optional route grounding is assembled through the same Knowledge/RAG,
   Second Mind memory, and SSRF-guarded web/fetch paths as first-party chat.
5. The final route output is converted back to the called provider's response
   shape; audit rows persist status, latency, usage, and bounded source/error
   summaries without prompt bodies or tokens.

## Persistence

One SQLite file for app state, encrypted provider/node secrets, declarative
provider profiles, Knowledge documents/chunks, gateway routes/events,
remote-node audit events,
content-addressed Ollama models in a movable `./models` folder, and agent
build/run workspaces under `./workspaces/<session id>`. Full schema in
[docs/DATA_MODEL.md](DATA_MODEL.md).

## Deployment

Local first-run: `python3 scripts/launch.py` installs missing app deps, starts
native Ollama when available, starts FastAPI + Vite, and opens the browser
without requiring Docker. On Windows, `AI Directive.bat` →
`scripts/install-windows.ps1` bootstraps the prerequisites first (Python, uv,
Node, Ollama via winget; elevation only for the install phase) and then hands
off to the same launcher; `AI Directive (full).bat` adds `-WithDocker`
(Docker Desktop install/start + `--with-search`). `scripts/stop.py` (wrapped by `Stop AI
Directive.command` / `.bat`) is the counterpart: it stops the app's own
backend/frontend processes (matched by command line, never foreign servers),
stops the bundled SearXNG/sandbox containers, and unloads Ollama models —
`--with-ollama` also stops the daemon. Local dev: `./dev.sh` (Vite proxies `/api` to FastAPI,
and starts SearXNG when Docker is available). Docker: a multi-stage image builds
the React app and serves it + the API from one FastAPI origin; `docker-compose.yml`
bundles Ollama (GPU override for the RTX 4060). The agent sandbox needs Docker;
running the app itself in a container additionally needs the host docker socket
mounted (see README).
