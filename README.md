<div align="center">

<img src="docs/assets/readme-banner.svg" alt="AI Directive banner" width="100%" />

# AI Directive

**A local-first AI hub for chat, councils, agents, workflows, knowledge, memory, and provider routing.**

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11+-3776AB.svg)
![React](https://img.shields.io/badge/react-19-61DAFB.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg)
![SQLite](https://img.shields.io/badge/storage-SQLite-003B57.svg)
![Local first](https://img.shields.io/badge/design-local--first-36e6a2.svg)

</div>

AI Directive is a desktop-style web app for running many AI workflows from one
local machine. It talks to local Ollama models, cloud providers through LiteLLM,
custom OpenAI-compatible provider profiles, and trusted AI Directive nodes on
your LAN.

It is not only a chat UI. The app includes a model council, multi-model group
rooms, side-by-side comparison, local Knowledge/RAG, inspectable long-term
Memory, a typed workflow engine, and an autonomous agent that can use tools and
run code in a Docker sandbox.

## Contents

- [Why this exists](#why-this-exists)
- [What you can do](#what-you-can-do)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Using models](#using-models)
- [CLI](#cli)
- [Safety model](#safety-model)
- [Testing](#testing)
- [Documentation map](#documentation-map)
- [Roadmap status](#roadmap-status)
- [Contributing](#contributing)

## Why this exists

Most AI apps make you choose between local control and product features. AI
Directive aims to keep the control local while still giving you higher-level
interaction patterns:

- **One model window** for local, cloud, custom gateway, and remote-node models.
- **Explicit orchestration** instead of hidden agent magic.
- **Inspectable context**: Knowledge, Memory, web sources, usage, and tool calls
  are visible in the UI.
- **Local-first state**: SQLite for app state, Markdown files for Memory, and
  local folders for imported/downloaded models.
- **Safe extension seams**: patterns are plugins, tools are registered once, and
  model-produced JSON goes through schema validation and retry.

## What you can do

| Area | What it does |
|---|---|
| **Chat** | Stream a reply from one selected model. Supports local/cloud/remote models, file/image attachments, web/Knowledge/Memory grounding, usage chips, queued messages, context compacting, and an opt-in read-only tool-calling mode. |
| **Council** | Send a prompt to multiple member models, then have a judge synthesize one final answer. Debate mode adds a critique round before judging. |
| **Group** | Put several models in one room. Same-round replies run in parallel; the next user turn includes the room transcript. |
| **Compare** | Run the same prompt against selected models side by side with sources, usage, and Markdown export. |
| **Research** | Create a Co-STORM-style research scaffold from a question and optional source notes. |
| **Knowledge** | Ingest pasted text, files, URLs, PDF, DOCX, and XLSX into local RAG. Tag documents and scope retrieval by tag. |
| **Memory** | Store long-lived notes as local Markdown, search/edit/forget them, review memory proposals, and opt chat/agent/CLI into explicit recall. |
| **Workflows** | Build typed pipelines with `ai`, `code`, `tool`, `council`, `map`, and `loop` steps. The planner prefers input/output schemas for every generated step. |
| **Agent** | Run a reason -> act -> observe loop with selected tools, optional approval, delegated roles, SKILL.md packs, and sandboxed code execution. |
| **Models** | Pull Ollama models, import local GGUFs, discover Hugging Face GGUFs, manage resident memory, activate cloud/free/paid models, and install custom provider profiles. |
| **Remote nodes** | Share models from another AI Directive instance over an authenticated LAN route. |
| **MCP** | Install reviewed MCP servers disabled by default, enable them explicitly, and use their tools from agents/workflows. |
| **Dev** | Check backend/Ollama/SearXNG/SQLite/sandbox/MCP/remote/cloud health and run provider smoke tests. |
| **CLI** | Use `aidir` for terminal chat, council/debate modes, safe code edits, memory, and project context. |

## Architecture

<img src="docs/assets/architecture.svg" alt="AI Directive architecture diagram" width="100%" />

The backend is intentionally explicit async Python rather than a heavy agent
framework. Important seams:

- `backend/app/patterns/` contains interaction patterns such as single chat,
  council, group, debate, self-refine, Self-MoA, team, and agent.
- `backend/app/tools.py` is the one registry shared by agents and workflows.
- `backend/app/structured.py` is the reliability core for JSON-shaped model
  outputs: schema constrain -> validate -> retry.
- `backend/app/registry.py` maps model ids to local, cloud, custom provider, or
  remote-node routes.
- `backend/app/context.py` and `backend/app/prompt_budget.py` decide how much
  context fits before a model call.
- `backend/app/rag.py`, `memory.py`, `grounding.py`, and `web.py` build explicit
  cited context blocks for chat/council/group/agent/CLI paths.

<img src="docs/assets/patterns.svg" alt="AI Directive interaction pattern diagram" width="100%" />

## Tech stack

| Layer | Stack |
|---|---|
| Frontend | React 19, Vite, TypeScript, Tailwind v4, shadcn/ui primitives, lucide icons |
| Backend | FastAPI, LiteLLM, Ollama APIs, async Python |
| Storage | SQLite, local Markdown memory notes, local model folders |
| CLI | Typer, Rich, prompt-toolkit/questionary |
| Sandbox | Docker container per code run, no network, read-only root filesystem, resource limits |
| Optional services | SearXNG for local web search, Langfuse for tracing, MCP stdio servers |

## Quick start

### Option A: Docker Compose

Use this when you want the app, Ollama, and SearXNG web search started together.

```bash
git clone https://github.com/<your-org-or-user>/ai-directive.git
cd ai-directive
docker compose up
```

Open [http://localhost:8080](http://localhost:8080).

Compose starts:

- `app` - FastAPI serving the API and built React UI.
- `ollama` - local model runtime, persisted in `./models`.
- `searxng` - local web search, published at [http://localhost:8888](http://localhost:8888).

GPU override:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up
```

macOS note: containerized Ollama is CPU-only on macOS. For Metal acceleration,
run Ollama natively and put this in `.env`:

```bash
OLLAMA_HOST=http://host.docker.internal:11434
```

Then run:

```bash
docker compose up app
```

### Option B: no-Docker desktop-style launcher

Use this for local development or first-run testing without Docker.

```bash
git clone https://github.com/<your-org-or-user>/ai-directive.git
cd ai-directive
python3 scripts/launch.py
```

The launcher installs missing backend/frontend dependencies, starts native
Ollama if the `ollama` command exists, starts FastAPI and Vite, then opens
[http://localhost:5173](http://localhost:5173).

Web search is disabled in this path unless `AIDIR_SEARXNG_URL` is set. To start
the bundled SearXNG service through Docker Compose:

```bash
python3 scripts/launch.py --with-search
```

To use an existing SearXNG instance without setting shell environment variables:

```bash
python3 scripts/launch.py --search-url http://localhost:8888
```

On macOS you can also double-click `AI Directive.command`.

On **Windows**, double-click `AI Directive.bat` (or right-click → *Run as
administrator*). It checks for Python, uv, Node.js, and Ollama, installs
whatever is missing through winget — asking for elevation only when an install
is actually needed — and then runs the same launcher. Re-running it is safe;
every step is idempotent. *(New and not yet exercised on many machines — if a
step fails, the window stays open with the error.)*

Want everything, including web search and the agent code sandbox? Use
**`AI Directive (full).bat`** instead — it additionally installs Docker
Desktop, starts it, waits for the engine, and launches with the bundled
SearXNG. Docker Desktop's very first install may require a reboot (WSL2) and a
one-time license acceptance; the script detects that, explains it, starts the
app without web search for that session, and a plain re-run afterwards
finishes the job.

To stop everything the app started — backend, frontend, the bundled SearXNG
and sandbox containers — and unload Ollama's models to free RAM, double-click
`Stop AI Directive.command` (macOS) / `Stop AI Directive.bat` (Windows), or run
`python3 scripts/stop.py`. The Ollama daemon itself stays running (it's a
shared service); add `--with-ollama` to stop it too. Foreign processes and
containers on the same ports are never touched.

### Option C: local dev with hot reload

```bash
git clone https://github.com/<your-org-or-user>/ai-directive.git
cd ai-directive
./scripts/setup.sh
cp backend/.env.example backend/.env
./dev.sh
```

Open [http://localhost:5173](http://localhost:5173).

`./dev.sh` starts:

- backend at [http://localhost:8000](http://localhost:8000)
- frontend at [http://localhost:5173](http://localhost:5173)
- SearXNG at [http://localhost:8888](http://localhost:8888) when Docker is
  available and no custom `AIDIR_SEARXNG_URL` is configured

Run services manually:

```bash
# optional search service
docker compose up -d searxng
export AIDIR_SEARXNG_URL=http://localhost:8888

# backend
cd backend
uv run uvicorn app.main:app --port 8000 --reload

# frontend, in another shell
cd frontend
npm run dev
```

## Configuration

Copy the backend example file for local development:

```bash
cp backend/.env.example backend/.env
```

Common settings:

| Variable | Purpose |
|---|---|
| `OLLAMA_HOST` | Ollama API base URL. Defaults to local/compose values depending on run mode. |
| `OPENAI_API_KEY` | Optional OpenAI key. |
| `ANTHROPIC_API_KEY` | Optional Anthropic key. |
| `GEMINI_API_KEY` | Optional Gemini key. |
| `OPENROUTER_API_KEY` | Optional OpenRouter key. Free models can be activated separately from paid routes. |
| `AIDIR_SEARXNG_URL` | Optional SearXNG base URL for web search. |
| `AIDIR_WEB_ENABLED=0` | Disable web search probing in no-Docker or offline setups. |
| `AIDIR_NODE_TOKEN` | Optional fixed token for serving this instance as a remote model node. |
| `AIDIR_ANTHROPIC_COMPAT_TOKEN` | Token for the local Anthropic-compatible `/v1/messages` adapter. |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | Optional tracing. |

Provider keys can also be stored from **Settings -> Models & keys**. The app
uses encrypted local storage when possible and never echoes saved keys back.

Custom providers are installed from JSON profile files in **Settings -> Models &
keys**. They let you add OpenAI-compatible gateways without changing Python code.
The provider profile defines ids, labels, base URL, auth, model rows, free/paid
status, and route tags.

## Using models

### Local Ollama models

Install [Ollama](https://ollama.com), then pull a model:

```bash
ollama pull llama3.1:8b
```

In the app, go to **Models** and refresh. You can also point Settings to another
Ollama host:

```text
http://<gpu-box-ip>:11434
```

Useful Ollama runtime settings:

```bash
OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
```

`docker-compose.yml` already sets these for the bundled Ollama service.

### Cloud and gateway models

Supported built-in cloud routes include OpenAI, Anthropic, Gemini, Ollama Cloud,
and OpenRouter. Imported provider profiles add more OpenAI-compatible routes.

Cloud models are shown in **Models -> Cloud** and can be activated/deactivated.
Paid/default-off routes require explicit activation so they do not silently show
up in pickers.

### Connection Control API gateway

Connection Control lets you give another local app one AI Directive token while
you decide what that token actually runs: direct Chat, Council, Group, Workflow,
Knowledge/RAG, Memory, Web, or a fixed model route. The external app sees an
OpenAI-compatible or Anthropic-compatible model alias; it does not see your real
provider keys, internal model choice, or orchestration.

Create and test routes from **Settings -> API gateway** or from the CLI:

```bash
cd cli
uv run aidir gateway create "Project docs" \
  --alias project-docs \
  --model ollama/qwen2.5-coder:7b \
  --api-style both \
  --limits '{"allow_paid":false,"max_prompt_tokens":12000}'

uv run aidir gateway list
uv run aidir gateway snippet
uv run aidir gateway test 1 "Answer using the configured route."
```

Use the printed one-time token as the client API key. OpenAI-compatible clients
use base URL `http://localhost:8000/v1` and call model `project-docs`:

```bash
curl http://localhost:8000/v1/chat/completions \
  -H 'Authorization: Bearer <gateway-token>' \
  -H 'Content-Type: application/json' \
  -d '{"model":"project-docs","messages":[{"role":"user","content":"Hello"}]}'
```

Anthropic-compatible clients use base URL `http://localhost:8000` and
`/v1/messages` with `x-api-key: <gateway-token>`.

### Embedded customer chat

AI Directive can publish a browser-safe chat widget for a website. The widget
uses a public `embed_...` key that is bound to one Connection Control route, so
the website cannot choose another model, provider, workflow, or RAG scope.

Create it from **Settings -> Embed chats**:

1. Create or choose a route in **Settings -> API gateway**. For a RAG assistant,
   enable **Documents** and set the Knowledge tags the route may use.
2. Open **Settings -> Embed chats**.
3. Choose the route, add allowed origins such as
   `https://customer.example.com` or `http://localhost:5173`, and set widget
   title/welcome text.
4. Create the widget and copy the one-time snippet:

```html
<script src="http://localhost:8000/embed/widget.js"
        data-aidir-key="embed_..."
        data-title="Hotel concierge"
        async></script>
```

For the included hotel RAG demo, ingest
`docs/fixtures/rag_hotel/aurora_hotel_guest_guide.md` with tags
`hotel-demo`, `aurora-harbor`, and `customer-support`. Create a gateway route
with Documents enabled and `doc_tags=["hotel-demo"]`, then bind an embed chat to
that route. Use `docs/fixtures/rag_hotel/aurora_hotel_eval.jsonl` as the test
question set and confirm the widget shows the hotel guide source chip.

### Claude Code / Free Claude Code

AI Directive can expose any Connection Control route as an Anthropic-compatible
Claude Code endpoint. Create the route with `--api-style anthropic` or `both`,
copy the one-time token, then print the launcher environment:

```bash
cd cli
uv run aidir gateway claude-code 1 --token aidir_...
```

That command prints the exports Claude Code-style clients expect:

```bash
export ANTHROPIC_BASE_URL=http://localhost:8000
export ANTHROPIC_AUTH_TOKEN=aidir_...
export ANTHROPIC_API_KEY=aidir_...
export ANTHROPIC_MODEL=project-docs
export ANTHROPIC_SMALL_FAST_MODEL=project-docs
claude --model project-docs
```

To launch directly, use either the CLI:

```bash
AIDIR_GATEWAY_TOKEN=aidir_... uv run aidir gateway claude-code 1 --run
```

For a simpler launcher that selects from your Anthropic-enabled gateway routes:

```bash
cd cli
uv run aidir claude-code
# or:
AIDIR_GATEWAY_TOKEN=aidir_... uv run aidir claude-code --route 1 --command "npx free-claude-code"
```

Because gateway tokens are stored write-only, pass the one-time token with
`--token` / `AIDIR_GATEWAY_TOKEN`, paste it when prompted, or use
`--rotate-token` to generate a fresh route token before launch.

or the repo script:

```bash
AIDIR_GATEWAY_TOKEN=aidir_... ./scripts/claude-code-aidir.sh 1 claude
```

This path supports `/v1/models`, `/v1/messages`, streaming messages, and
`/v1/messages/count_tokens`. Claude Code's tool execution still happens in
Claude Code; AI Directive receives the final Anthropic-compatible model request
and routes it to the configured chat/council/group/workflow route.

### Remote AI Directive nodes

Remote nodes let another AI Directive instance expose its local chat models over
your LAN with a bearer token.

High-level flow:

1. On the machine serving models, open **Settings -> Remote nodes**.
2. Use **Share this computer** to see LAN URLs and generate/copy a serving token.
3. On the controller machine, add a remote node with name, URL, token, timeout,
   and request-size limit.
4. Click **Check**. Remote models appear as `remote/<node>/<model>`.

See [docs/REMOTE_NODES.md](docs/REMOTE_NODES.md) for protocol and hardening
details.

## CLI

The CLI talks to the same backend.

```bash
cd cli
uv sync
uv run aidir models
uv run aidir ask "Explain async Python in two paragraphs."
uv run aidir ask "Summarize this file" ../README.md
uv run aidir edit "add type hints" path/to/file.py
```

Interactive commands include pattern switches such as `/single`, `/solo`,
`/refine`, `/council`, `/debate`, and `/group`, plus model/member pickers.

See [docs/cli.md](docs/cli.md).

## Safety model

AI Directive is local-first, but not trust-everything. Important boundaries:

- **Agent code execution is sandboxed**. Generated commands run in Docker with
  no network, read-only root filesystem, CPU/memory/pid caps, and only the
  workspace mounted writable.
- **Tools are explicit**. Built-in and MCP tools use one registry, and mutating
  tools are gated in workflows/agent approval paths.
- **MCP servers install disabled**. Enabling a server is an explicit trust
  decision because MCP starts host processes.
- **Web fetch/search are guarded**. URL fetches reject private/reserved targets
  and cap size/time.
- **Keys are not exposed to sandboxes**. Provider secrets stay in env/keychain or
  encrypted local storage.
- **Grounded answers show sources**. RAG, memory, and web sources are visible as
  chips/citations instead of hidden prompt stuffing.
- **Context compacting is visible**. Chat tools expose memory mode, compact-now,
  and compacting model selection.

## Testing

Common checks:

```bash
# backend
cd backend
uv run --group dev pytest

# frontend typecheck + production build
cd frontend
npm run build

# CLI
cd cli
uv run pytest
```

Focused checks used often during development:

```bash
cd backend
uv run --group dev pytest tests/test_research_patterns.py tests/test_evals.py tests/test_api_docs.py
uv run python -c "import app.main"
```

The CI workflow runs backend tests, frontend build, and security/reporting gates.

## Documentation map

The `docs/` tree is part of the project contract. Each maintained doc declares
which files it covers in an `AI-DOC` header.

| Doc | Use it for |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Request/data flow and extension seams |
| [docs/API.md](docs/API.md) | HTTP/SSE endpoint contract |
| [docs/DATA_MODEL.md](docs/DATA_MODEL.md) | SQLite schema and persisted state |
| [docs/frontend.md](docs/frontend.md) | React app shape, components, API client |
| [docs/backend/core.md](docs/backend/core.md) | FastAPI core modules, model registry, context, RAG, memory, provider routing |
| [docs/backend/patterns.md](docs/backend/patterns.md) | Pattern interface and interaction modes |
| [docs/backend/agent.md](docs/backend/agent.md) | Agent loop, tools, sandbox, roles, skills |
| [docs/backend/workflow.md](docs/backend/workflow.md) | Workflow engine and scheduler |
| [docs/backend/evals.md](docs/backend/evals.md) | Verifiable eval harness and cost reports |
| [docs/REMOTE_NODES.md](docs/REMOTE_NODES.md) | Multi-computer model routing |
| [docs/SECOND_MIND.md](docs/SECOND_MIND.md) | Memory design and safety rules |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Current project plan and completed phases |
| [docs/MAINTENANCE.md](docs/MAINTENANCE.md) | Dependency and operational notes |

If you change a covered file, update its matching doc in the same change.

## Roadmap status

Implemented:

- Local/cloud/remote model registry and pickers
- Chat, Council, Debate, Group, Compare, Research, Workflows, Agent
- Knowledge/RAG with tags, hybrid retrieval, citations, PDF/DOCX/XLSX ingestion,
  optional MarkItDown conversion, and RAG quality eval fixtures
- Second Mind memory with local Markdown notes, proposals, recall, and CLI hooks
- OpenRouter and custom provider profiles
- Remote AI Directive nodes
- MCP server management and trust gate
- Prompt budget and context compacting
- Anthropic-compatible local `/v1/messages`
- Connection Control API gateway routes for OpenAI/Anthropic-compatible tokens
- Browser-safe embedded customer chat widgets backed by route-bound public keys
  and origin allowlists
- Hotel customer-service RAG fixture for embedded-chat evaluation
- Eval harness with negative controls and cost-per-correct reporting
- CI/security gates and provider smoke checks

Active/open themes:

- Future Agentic Chat modes such as Fusion, Advisor, and Subagent, with Direct
  Chat kept as the default until a mode is explicitly enabled.
- More MCP/security hardening as host-executed tools become more useful.
- Optional model-assisted RAG reranking and Memory follow-ups driven by evals
  and real-usecase QA.
- Evidence-based promotion of research modes such as Self-MoA into the main UI.
- Real-client compatibility follow-up for Connection Control gateway routes as
  external apps are tested.
- Faster local inference experiments when Ollama exposes the required paths.

See [docs/ROADMAP.md](docs/ROADMAP.md) for the detailed plan.

## Contributing

Issues and PRs are welcome.

Before opening a PR:

1. Run the relevant tests/builds.
2. Update docs for files covered by an `AI-DOC` header.
3. Keep changes scoped. Patterns go in `backend/app/patterns/`; shared tools go
   in `backend/app/tools.py`; frontend API calls go through `frontend/src/api.ts`.
4. Do not commit secrets, model weights, local databases, or generated runtime
   state.

Useful local commands:

```bash
git status --short
cd backend && uv run --group dev pytest
cd frontend && npm run build
cd cli && uv run pytest
```

## License

[Apache License 2.0](LICENSE) © contributors. See [NOTICE](NOTICE).
