# AI Directive

A local-first hub for talking to many AI models — local (free, via Ollama) and
paid cloud APIs — through one window. This is **Phase 1: the model hub + unified
streaming chat**, the foundation the later patterns (council/judge, multi-AI
group chat, build & run workspace) plug into.

## Architecture

```
Browser (React + Vite)
        │  /api  (Vite proxy)
        ▼
FastAPI backend  ──►  pattern engine (single_chat today; council/group/build later)
        │                     │
        │                     ▼
        │              LiteLLM gateway  ──►  Ollama (local)  +  OpenAI / Claude / Gemini (cloud)
        ▼
     SQLite (conversations, messages, settings)
```

The key design choice: **a "pattern" is a plugin** (`backend/app/patterns/`). Adding
the next concept you read about is a new file implementing the same `Pattern`
interface — not a rewrite.

## Requirements

- Python 3.11+ with [uv](https://docs.astral.sh/uv/)
- Node 20+
- (Optional) [Ollama](https://ollama.com) for free local models
- (Optional) API keys for OpenAI / Anthropic / Gemini

## Setup

```bash
# 1. Backend deps
cd backend && uv sync && cd ..

# 2. Frontend deps
cd frontend && npm install && cd ..

# 3. Configure (optional — the app runs without any of this, just with fewer models)
cp backend/.env.example backend/.env
#   then edit backend/.env: add cloud API keys and/or your Ollama host
```

## Run

### Option A — Docker (one command, all services)

Runs the app (API + UI on one origin) and Ollama together:

```bash
docker compose up            # then open http://localhost:8080
```

- Cloud keys (optional): create a `.env` next to `docker-compose.yml` with
  `OPENAI_API_KEY=…`, `ANTHROPIC_API_KEY=…`, `GEMINI_API_KEY=…`.
- **NVIDIA GPU (the RTX 4060 PC):** add the override for CUDA:
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.gpu.yml up
  ```
- **Mac speed note:** a containerized Ollama is CPU-only on macOS (no Metal). For
  full speed, run Ollama natively and point the app at it — put
  `OLLAMA_HOST=http://host.docker.internal:11434` in `.env` and start just the app:
  `docker compose up app`.

### Option B — local dev (hot reload)

```bash
./dev.sh          # starts backend :8000 + frontend :5173 → http://localhost:5173
```

Or separately:

```bash
cd backend  && uv run uvicorn app.main:app --port 8000 --reload
cd frontend && npm run dev
```

## Using local models (free)

Install Ollama, then pull a model that fits your hardware:

```bash
ollama pull llama3.1:8b      # good on an 8GB-VRAM GPU like the RTX 4060
```

To use your **RTX 4060 PC** from another machine: run Ollama on the PC, then in
the app's **Settings**, set the Ollama host to `http://<pc-ip>:11434`. The local
model list refreshes automatically when the daemon is reachable.

### Tuning Ollama's memory use (native daemon)

These are environment variables for the **Ollama process itself** (not this
app's backend), so set them where you start `ollama serve`. They let bigger
models / longer context fit in tight VRAM/RAM:

- `OLLAMA_FLASH_ATTENTION=1` — cuts KV-cache memory 30–50%, faster, no quality loss.
- `OLLAMA_KV_CACHE_TYPE=q8_0` — ~halves context memory at a tiny precision cost
  (requires flash attention).

```bash
OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
# persist for `brew services` on macOS:
launchctl setenv OLLAMA_FLASH_ATTENTION 1
launchctl setenv OLLAMA_KV_CACHE_TYPE q8_0
brew services restart ollama
```

The bundled Docker `ollama` service already sets both (see `docker-compose.yml`).

### Where downloaded models live (movable folder)

- **Docker:** models are stored in the project's `./models/` folder (bind-mounted
  into Ollama). You can copy, move, or back it up — it's a plain folder.
- **Native:** point Ollama at any folder with `OLLAMA_MODELS=/path/to/folder`
  before `ollama serve`.

Ollama stores models as content-addressed blobs (manifests + sha256 layers), so
back up the **whole folder** rather than expecting one file per model.

### Importing a model file (instead of downloading)

Got a `.gguf` already? In **Models → + Add models → Import a model file**, give it
a name and a path:

- **Docker:** drop the file in the project's `./imports/` folder and use the path
  `/imports/yourmodel.gguf`.
- **Native:** use the absolute path on the machine running the backend.

The backend hashes the file, uploads it to Ollama, and registers it — so it works
even when Ollama runs on another machine.

## API (backend)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | liveness + ollama reachability |
| GET | `/api/models` | local + cloud models, with availability |
| GET | `/api/patterns` | registered interaction patterns |
| GET/PUT | `/api/settings` | view / change the Ollama host |
| GET/POST | `/api/conversations` | list / create |
| GET/DELETE | `/api/conversations/{id}` | fetch (with messages) / delete |
| POST | `/api/chat` | **SSE stream** of a model reply (persists both messages) |

## Roadmap

1. **Model hub + unified chat** ✅
2. **Council / judge** — fan out to N models, a judge synthesizes the best answer ✅
3. **Multi-AI group chat** — models converse with you and each other ✅
4. **Build & run workspace** — an agent reasons, uses tools, and runs code in a
   Docker sandbox ✅ (see **Agent** below)

## Agent (Phase 4)

The **Agent** page runs a single agent in a reason → act → observe loop. It
picks one tool at a time; tool selection is schema-constrained (the same
constrain + validate + retry core the workflow engine uses), so small local
models call tools reliably.

- **Read-only mode** (default): `read_file`, `list_dir`.
- **Build/run workspace**: tick *Build/run workspace* to give the agent a fresh
  sandboxed folder plus `write_file` and `run_command`. Commands run in a
  throwaway Docker container with **no network**, a read-only root filesystem,
  and CPU/memory/pid limits — only the workspace is writable, and the backend's
  API keys are never visible inside it.
- **Approve mode**: pause before every file write / command and approve or
  reject it from the UI.

Sessions, steps, and answers are saved; click any past run to replay it.

Requires Docker for the build/run workspace. The sandbox image is
`python:3.11-slim` by default — override with `AIDIR_SANDBOX_IMAGE` (and the
`AIDIR_SANDBOX_CPUS/MEMORY/PIDS/TIMEOUT` limits).

> **Running the app itself in Docker:** for the sandbox to work, the app
> container needs access to the host Docker daemon (mount `/var/run/docker.sock`)
> and the workspaces folder must be a host path the daemon can bind-mount.
> Running the app natively (the default `./dev.sh`) needs none of this.

## Security note

Cloud keys are resolved as **env var → OS keychain → none** and are **not**
passed into the sandbox. Prefer the keychain over plaintext `.env`:

```bash
keyring set ai-directive OPENAI_API_KEY      # (or ANTHROPIC_API_KEY / GEMINI_API_KEY)
```

Agent file/command tools are confined to the session workspace and run
sandboxed; the `code` workflow step still runs on the host unless you set
`AIDIR_SANDBOX_CODE_STEP=1`.
