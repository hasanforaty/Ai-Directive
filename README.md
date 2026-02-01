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

1. **Model hub + unified chat** — this phase ✅
2. **Council / judge** — fan out to N models, a judge synthesizes the best answer
3. **Multi-AI group chat** — models converse with you and each other
4. **Build & run workspace** — AIs implement an idea into a runnable project (Docker-sandboxed)

## Security note

For now, cloud keys live in `backend/.env` (git-ignored). When you start sharing
this or running untrusted code in Phase 4, move keys to the OS keychain and run
generated projects in a sandboxed container — see the roadmap discussion.
