<div align="center">

# AI Directive

**A local-first hub for many AI models — local, remote LAN nodes, and cloud/provider profiles — through one window.**

Beyond plain chat: a council of models with a judge, multi-AI group chat, a typed
workflow engine, and an autonomous agent that writes and runs code in a Docker sandbox.

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11+-3776AB.svg)
![React](https://img.shields.io/badge/react-19-61DAFB.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg)

</div>

---

## What it does

| Feature | What you get |
|---|---|
| **Chat** | Stream a reply from any one model — local or cloud — in a single window. |
| **Council / Judge** | Fan a question out to N models in parallel; a judge model synthesizes the best answer. |
| **Group chat** | Several AIs take turns in one thread, each responding to you *and* to each other. |
| **Compare** | Run the same prompt against selected models side by side with route, source, usage, and export details. |
| **Knowledge + Web** | Ingest pasted text, files, URLs, PDFs/DOCX/XLSX into local RAG, tag Knowledge for scoped retrieval, use SearXNG search or exact URL web-fetch grounding, and keep source chips on answers. |
| **Memory** | Keep inspectable Second Mind notes as local Markdown files, search/edit/forget them, review proposed memories, and opt chat/agent/CLI runs into explicit recall. |
| **Workflows** | Chain typed steps (`ai`, `code`, `tool`, `council`, `loop`, `map`) into a validated pipeline. Build one by hand or let the planner draft typed input/output contracts. Schedule it with a friendly builder. |
| **Agent** | A reason → act → observe loop that picks tools one at a time, can use SKILL.md packs, delegate to sub-agents by role, and writes/runs code in a cancellable sandbox — with an optional human approval gate. |
| **Model manager** | Browse a curated catalog, search Ollama's library and Hugging Face GGUFs, pull/import/download with hardening, load/unload models, and manage cloud/custom provider routes. |
| **Settings + Dev** | Manage encrypted provider keys, provider-profile JSON, remote nodes, agent roles/skills, MCP servers, response profile, service health, and live provider smoke checks. |
| **CLI (`aidir`)** | Terminal chat and **safe** code edits (diff preview + git checkpoint) backed by your local models or a council. |

The core design choice: **a "pattern" is a plugin** (`backend/app/patterns/`). Each
interaction concept is one file implementing the same `Pattern` interface — adding the
next idea is a new file, not a rewrite. The reliability spine is
`structured.complete_json` (schema-constrain → validate → retry), reused everywhere a
model must return well-formed data: workflow steps, agent tool selection, team verdicts.

## Architecture

```
Browser (React 19 + Vite, Tailwind + shadcn/ui)
        │  /api  +  SSE  (Vite proxy in dev)
        ▼
FastAPI backend
        ├── patterns/        single · council · group · agent · team   (plugins)
        ├── workflow.py      typed step pipeline + APScheduler
        ├── tools.py         one builtin/MCP tool registry shared by agent + workflows
        ├── sandbox.py       cancellable Docker isolation (no network, ro-rootfs, cpu/mem/pid caps)
        ├── structured.py    complete_json — the reliability core
        ├── grounding.py     Docs/Web context for Chat/Council/Group
        ├── rag.py           local Knowledge ingestion + retrieval
        ├── memory.py        file-backed Second Mind notes + recall review queue
        ├── context.py       per-model history budgeting + memory controls
        ├── registry.py      local/cloud/custom/remote model id → route
        ├── provider_profiles.py  provider JSON import
        ├── remote_nodes.py  authenticated remote model nodes
        └── diagnostics.py   first-run/dev health checks
        │
        ▼
LiteLLM gateway  ──►  Ollama local/cloud + OpenAI / Anthropic / Gemini + OpenRouter / custom profiles
        │
        ├── Remote AI Directive nodes
        ├── SearXNG / web fetch
        └── MCP stdio servers
        ▼
SQLite (conversations, messages, workflows, runs, agent sessions, Knowledge, memory index, settings)
```

## Requirements

- Python 3.11+ with [uv](https://docs.astral.sh/uv/)
- Node 20+
- (Optional) [Ollama](https://ollama.com) for free local models
- (Optional) Docker — used for bundled SearXNG web search and required for the
  agent's build/run sandbox
- (Optional) API keys for OpenAI / Anthropic / Gemini / OpenRouter or imported
  OpenAI-compatible provider profiles

## Quick start

### Option A — Docker (one command, all services)

```bash
docker compose up            # then open http://localhost:8080
```

Starts the app, Ollama, and bundled SearXNG web search. Override
`AIDIR_SEARXNG_URL` only if you want a different self-hosted search instance.

- Cloud keys (optional): create a `.env` next to `docker-compose.yml` with
  `OPENAI_API_KEY=…`, `ANTHROPIC_API_KEY=…`, `GEMINI_API_KEY=…`.
- **NVIDIA GPU:** add the CUDA override:
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.gpu.yml up
  ```
- **macOS speed note:** containerized Ollama is CPU-only on macOS (no Metal). For
  full speed, run Ollama natively and point the app at it — put
  `OLLAMA_HOST=http://host.docker.internal:11434` in `.env` and start just the app:
  `docker compose up app`.

### Option B — local no-Docker launcher

```bash
python3 scripts/launch.py          # installs missing app deps, starts servers, opens http://localhost:5173
```

On macOS you can also double-click `AI Directive.command`. The launcher does not
require Docker: it starts native Ollama if the `ollama` command is installed,
starts FastAPI + Vite, and opens the browser. Web search is disabled by default
in this no-Docker path unless `AIDIR_SEARXNG_URL` is already set; pass
`--with-search` to start the bundled SearXNG service via Docker Compose.

### Option C — local dev (hot reload)

```bash
# 1. deps — one shot (backend + CLI + frontend, all from lockfiles)
./scripts/setup.sh
#   …or manually:
#   cd backend && uv sync && cd ..
#   cd frontend && npm install && cd ..

# 2. config (optional — app runs without it, just with fewer models)
cp backend/.env.example backend/.env   # then add cloud keys / Ollama host

# 3. run both servers
./dev.sh                                # SearXNG if Docker is available, backend :8000 + frontend :5173
```

Dependencies are lockfile-managed, so there's nothing to install by hand. For
updating deps and optional services, see [docs/MAINTENANCE.md](docs/MAINTENANCE.md).

Or run them separately:

```bash
docker compose up -d searxng            # optional, enables Web grounding at http://localhost:8888
export AIDIR_SEARXNG_URL=http://localhost:8888
cd backend  && uv run uvicorn app.main:app --port 8000 --reload
cd frontend && npm run dev
```

## Using local models (free)

Install Ollama, then pull a model that fits your hardware:

```bash
ollama pull llama3.1:8b      # good on an 8GB-VRAM GPU like an RTX 4060
```

To use a remote GPU box from another machine: run Ollama on the box, then in the
app's **Settings** set the Ollama host to `http://<box-ip>:11434`. The local model
list refreshes automatically when the daemon is reachable.

### Tuning Ollama's memory use (native daemon)

Set these on the **Ollama process** (not this app's backend) where you start
`ollama serve` — they let bigger models / longer context fit in tight VRAM/RAM:

- `OLLAMA_FLASH_ATTENTION=1` — cuts KV-cache memory 30–50%, faster, no quality loss.
- `OLLAMA_KV_CACHE_TYPE=q8_0` — ~halves context memory at a tiny precision cost
  (requires flash attention).

```bash
OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
```

The bundled Docker `ollama` service already sets both (see `docker-compose.yml`).

### Where downloaded models live (movable folder)

- **Docker:** models live in the project's `./models/` folder (bind-mounted into
  Ollama) — a plain folder you can copy, move, or back up.
- **Native:** point Ollama at any folder with `OLLAMA_MODELS=/path/to/folder`.

Ollama stores models as content-addressed blobs (manifests + sha256 layers), so
back up the **whole folder**, not one file per model.

### Importing a model file

Got a `.gguf` already? In **Models → + Add models → Import a model file**, give it a
name and a path:

- **Docker:** drop the file in `./imports/` and use the path `/imports/yourmodel.gguf`.
- **Native:** use the absolute path on the machine running the backend.

## CLI

The `aidir` CLI is a thin, stateless client over the same backend:

```bash
cd cli && uv sync
uv run aidir models                       # list models + availability
uv run aidir ask "explain async in Python"
uv run aidir ask "summarize" notes.md --council
uv run aidir edit "add type hints" app.py # diff preview + git checkpoint, then confirm
```

## API (selected)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | liveness + Ollama reachability |
| GET | `/api/models` | local + cloud models, with availability |
| GET | `/api/patterns` | registered interaction patterns |
| GET/POST | `/api/conversations` | list / create |
| POST | `/api/chat` | **SSE** stream of a reply (persists both messages) |
| GET/POST | `/api/workflows` | list / create workflows |
| POST | `/api/workflows/{id}/run` | run a workflow in the background |
| POST | `/api/agent/run` | start an agent session |
| POST | `/api/agent/{id}/approve` | approve/reject a pending tool call |

See [`docs/API.md`](docs/API.md) for the full surface, and [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
for the request/data flow and extension seams.

## Agent & sandbox safety

The **Agent** runs a single agent in a reason → act → observe loop; tool selection is
schema-constrained, so small local models call tools reliably.

- **Read-only mode** (default): `read_file`, `list_dir`.
- **Build/run workspace**: gives the agent a fresh sandboxed folder plus `write_file`
  and `run_command`. Commands run in a throwaway Docker container with **no network**,
  a read-only root filesystem, and CPU/memory/pid limits — only the workspace is
  writable, and the backend's API keys are never visible inside it.
- **Approve mode**: pause before every write/command and approve or reject it.
- **Personas**: delegated/team roles are markdown files. Built-ins live in
  `backend/app/agents/personas/`; put local role files in `AIDIR_AGENT_ROLES_DIR`
  to add or override personas without editing Python. Settings also includes a
  reviewed starter-role catalog you can install locally before editing.

Cloud keys resolve as **env var → OS keychain → encrypted SQLite → none** and are
never passed into the sandbox. Prefer the keychain/encrypted Settings flow over
plaintext `.env`:

```bash
keyring set ai-directive OPENAI_API_KEY   # (or ANTHROPIC_API_KEY / GEMINI_API_KEY)
```

## Observability (optional)

Trace every model call — tokens, latency, cost — across chat, council, group,
workflows, and the agent with [Langfuse](https://langfuse.com). It's **off by
default** (local-first stays zero-config) and **non-fatal** (if Langfuse is
unreachable, your chat still works). Turn it on by providing both keys:

```bash
# in backend/.env (or the OS keychain: keyring set ai-directive LANGFUSE_PUBLIC_KEY)
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=http://localhost:3000     # self-hosted; or https://cloud.langfuse.com
```

Self-host Langfuse with its own Docker Compose (see the
[Langfuse self-hosting guide](https://langfuse.com/self-hosting)), then restart
the backend — every `litellm` call is traced automatically via a single global
callback (no per-feature wiring).

## Documentation

The `docs/` tree documents every part of the codebase; each doc declares the files it
covers and is kept in sync with the code. Start with
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Current phase planning lives in
[`docs/ROADMAP.md`](docs/ROADMAP.md). Multi-computer model routing design and
implementation notes live in [`docs/REMOTE_NODES.md`](docs/REMOTE_NODES.md).
Open logical gaps from the latest audit live in
[`docs/GAP_AUDIT.md`](docs/GAP_AUDIT.md).

## Roadmap

- [x] Model hub + unified streaming chat
- [x] Council / judge
- [x] Multi-AI group chat
- [x] Typed workflow engine + scheduler + AI planner
- [x] Agent: ReAct loop, Docker sandbox, role delegation, team pipeline
- [x] UI redesign onto Tailwind + shadcn/ui
- [x] Observability via opt-in Langfuse tracing
- [x] MCP tool integration: stdio discovery, Settings UI, catalog, and tool pickers
- [x] Web search + retrieval-augmented chat: SearXNG/web fetch, local RAG, Knowledge page, sources
- [x] CI + security gate: tests/build on PRs, gitleaks + pip-audit blocking, Semgrep/Trivy report-only
- [x] Evaluation harness for single vs council/group/team quality and cost
- [x] Evaluation harness expansion: negative controls and stable reports
- [x] File-backed agent roles + skills with reviewed starter roles and Settings management
- [x] Curated skills catalog and install flow
- [x] GitHub role/skill import review pipeline
- [x] OpenRouter provider support with free-model discovery and paid-model opt-in
- [x] Custom provider profiles with AgentRouter supplied as JSON, namespaced gateway routes, and paid-model opt-in
- [x] Provider route filters and badges for local/direct/gateway/remote model choices
- [x] Chat usage telemetry: provider exact tokens when available, estimates as fallback, conversation totals
- [x] Remote AI Directive nodes: authenticated multi-computer model routing
- [x] Remote Nodes V2 hardening: timeouts, request limits, latency checks, safe audit events
- [x] Workflow generated-code safety: AI-planned Python runs in sandbox or needs explicit host-run approval
- [x] MCP catalog trust gate: recommended servers install disabled and require explicit trust before host execution
- [x] MCP `npx` cache isolation: catalog Node servers use an app-owned npm cache
- [x] Chat queued steering: multiple editable queued messages send FIFO while a response streams
- [x] Direct GGUF download hardening: public-URL guard, redirect checks, timeout, and size cap
- [x] Agent data-file setup hardening: invalid attachments cannot leave stuck running sessions
- [x] Dev status + live provider smoke checks with classified provider failures
- [x] Workflow mutating-tool trust gate for manual and scheduled runs
- [x] Web-grounding failure semantics: no silent ungrounded answer when web retrieval was requested
- [x] Web Fetch chat tool: exact public URLs can be fetched into Chat/Council/Group/Compare turns
- [x] Mobile UI polish for composer controls and the Models memory summary
- [x] Workflow planner typed step contracts: AI plans prefer input/output schemas and preserve them through review
- [x] Run cancellation hardening: workflow code and sandboxed commands terminate child processes/containers
- [x] RAG phase 2: tagged Knowledge scopes for chat/council/group/agent retrieval
- [x] RAG quality pass: hybrid vector + lexical retrieval
- [x] Stabilization report intake: classify external tester/debugger reports and turn validated issues into fix phases
- [x] Second Mind memory design: app/user memory, project memory, CLI behavior, safety rules, and inspectable controls
- [x] Second Mind memory backend MVP: file-backed stores, APIs, search, tags, and project isolation foundation
- [x] Second Mind memory recall: Chat/Council/Group/Agent/CLI integration with visible source chips
- [x] Second Mind memory inspector and CLI commands
- [x] Second Mind memory reviewed proposal queue plus first eval/safety hardening
- [x] Anthropic-compatible local `/v1/messages` endpoint for external clients
- [x] Prompt budget + context compacting: final budget pass for history, RAG, memory, web, files, CLI project context, paid-route preflight, compacting-model selection, and manual compact-now controls
- [x] RAG quality follow-up: diversity reranking, source/citation labels, and cleaner grounded source prompts
- [x] Compare N models side-by-side
- [x] No-Docker / desktop-style first-run launcher
- [ ] Research-backed orchestration patterns: Solo Performance Prompting, Self-Refine, Debate, Chain-of-Agents, and Co-STORM scaffold
- [ ] Faster local inference (true speculative decoding is parked until Ollama supports our GGUF path)

## Contributing

Issues and PRs welcome. Before changing backend behavior, run the tests:

```bash
cd backend && uv run pytest
cd frontend && npm run build      # typecheck + build
```

If you change a file covered by a doc in `docs/`, update that doc in the same change.

## License

[Apache License 2.0](LICENSE) © contributors. See [`NOTICE`](NOTICE).
