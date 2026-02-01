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

```bash
./dev.sh          # starts backend :8000 + frontend :5173
```

Open http://localhost:5173.

Or run them separately:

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
