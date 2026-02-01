# Project status & knowledge dump

_Last updated: 2026-06-20. This is the working memory for the project — what's
done, what's known to be rough, and what's left. Read this first when resuming._

## Where we are

Local-first multi-model AI hub ("AI OS"). Three phases shipped, all committed:

| Phase | What it delivers | Commit |
|---|---|---|
| 1 — Model hub + unified chat | Register local (Ollama) + cloud models; stream chat from any of them; SQLite persistence | `e5f1000` |
| 2 — Council / judge | N models answer in parallel, a judge synthesizes the best answer | `0fc2008` |
| 2.5 — Model manager | In-app "Add AI" page: browse catalog, install/remove models with live progress, "fits your machine" badge | `c3e8c7d` |

**Remaining roadmap:** Phase 3 — multi-AI group chat (models converse with you
and each other). Phase 4 — build & run workspace (AIs implement an idea into a
runnable, Docker-sandboxed project). Currently **paused before Phase 3** to
refine what exists.

## How to run

```bash
# Docker — one command (app API+UI on :8080, Ollama bundled):
docker compose up
#   GPU (RTX 4060 PC):  docker compose -f docker-compose.yml -f docker-compose.gpu.yml up
#   Mac fast Ollama:    set OLLAMA_HOST=http://host.docker.internal:11434 in .env, then: docker compose up app

# Local dev (hot reload):
./dev.sh                                  # backend :8000 + frontend :5173
# or separately:
cd backend  && uv run uvicorn app.main:app --port 8000 --reload
cd frontend && npm run dev
# local models:
/opt/homebrew/opt/ollama/bin/ollama serve   # (or brew services start ollama)
```
App: http://localhost:5173

## Architecture recap

Browser (React+Vite) → FastAPI backend → pattern engine → LiteLLM gateway →
Ollama (local) + cloud APIs. SQLite for conversations/messages/settings.
Patterns are plugins under `backend/app/patterns/` implementing one `Pattern`
interface (`single_chat`, `council` today). See README.md for the diagram.

## Key design decisions (don't relitigate without reason)

- Browser web app, not desktop (Tauri rejected) — user chose local web app.
- Orchestration is hand-rolled async Python over LiteLLM, NOT a heavy framework
  (LangGraph/CrewAI/etc.) — chosen so the user can read/learn/tinker the patterns.
- React+Vite frontend (Reflex rejected) — later features need a real frontend.
- Local runtime = Ollama (MIT, bundleable); gateway = LiteLLM; never OpenRouter
  for local+cloud (it can't reach local Ollama).
- Commits carry the repo-local identity `hasan foraty <hasanforaty19@gmail.com>`
  and must NOT mention AI/Claude (standing user directive).

## Hardware

Dev/test: Apple Silicon **M1, 16GB RAM**. Ollama installed via Homebrew at
`/opt/homebrew/opt/ollama/bin/ollama`. Small models (`llama3.2:3b`,
`qwen2.5:3b`, `gemma2:2b`) were partially pulled then paused — resume anytime,
Ollama caches by layer. Final/workhorse machine: **PC with RTX 4060 (8GB VRAM)
+ 32GB RAM** (point the app's Ollama host at it over LAN via Settings).

## ⚠️ Verification gaps (important)

- **No real model generation has ever run end-to-end.** Every chat/council test
  so far exercised the *error path* (no model/key present) — the plumbing is
  proven, but we've never watched actual tokens or a real judge synthesis. The
  first refinement should close this: install one small model and do a real run.
- UI has been built and type-checks/builds, but not click-tested in a browser by
  us (the user is now doing that).

## Known limitations / refinement backlog

Grouped, roughly prioritized within each group.

### Correctness & confidence
- Real end-to-end run never done (see above). **← do first**
- No automated tests anywhere (no pytest/vitest, no CI).
- No timeouts on `litellm.acompletion` — a stuck model hangs the stream.
- No cap on council concurrency — many members could overload a small machine.
- Council persists only the judge's answer; member answers are live-only, so
  reopening a past council turn shows just the final answer (by design, but a
  known limitation if we want full review history).

### Done in refinement pass
- Model manager reworked into a **persistent editable library** (SQLite
  `library` table): add-to-list ≠ download; uninstall (free disk) ≠ forget
  (remove entry); purpose/family **filters**; **live search** to add models
  (ollamadb.dev, override `LIBRARY_SEARCH_URL` to self-host); metadata backfill
  from Ollama `/api/show` after install. (Live search needs a connected machine
  to verify — external HTTP is blocked in the build sandbox.)

### UX / polish
- Assistant output is plain text (`white-space: pre-wrap`) — **no markdown or
  code-block rendering**. Biggest visible quality gap.
- No "stop generating" button (can't abort a stream).
- No copy-to-clipboard on messages.
- Conversation list doesn't show the model/pattern used.
- Errors render inline as raw LiteLLM strings — not friendly.
- Empty state could nudge to the Models tab when nothing is installed.
- Desktop-only; no mobile/responsive pass. Accessibility is minimal.

### Code health
- `main.py` is growing — could split into routers (chat / models / conversations
  / library) before Phase 3 adds more.
- FastAPI `@app.on_event("startup")` is deprecated → move to lifespan handler.
- SQLite calls are sync inside async routes (fine for single-user; aiosqlite or
  threadpool if it ever matters).
- Cloud model IDs (esp. Gemini) are best-guess defaults — verify/curate.

### Security
- Cloud API keys live in `backend/.env` plaintext (git-ignored). Move to OS
  keychain before sharing the app or running untrusted code (Phase 4).
- No key-management UI; keys are file-only today.

## Suggested refinement order (proposal, user decides)

1. **Close the verification gap** — install a small model, confirm real chat +
   real council synthesis. Fast, foundational, builds confidence.
2. **Markdown + code rendering** — the biggest visible polish win; makes every
   model's output readable.
3. **Code health** — split routers, lifespan handler, basic tests — easier and
   safer to build Phase 3 on.
4. **UX niceties** — stop button, copy, conversation labels, friendlier errors.
5. **Security** — keychain for keys (before any sharing / Phase 4).
