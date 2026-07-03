<!-- AI-DOC
covers: cross-session execution plan for the improvement tracks
directive: This is a working plan, not architecture docs. When you complete an
           item, move it to "Done" with its commit hash and update the designs
           below if reality diverged. Add new tracks at the bottom.
last-verified: 2026-07-02
-->

# Improvement tracks — execution plan & handoff

This file lets any AI session continue the improvement program without
re-deriving context. It records **how to work**, **what is done**, and
**ready-to-execute designs** for what remains. The findings ledger with
measurements lives in [IMPROVEMENTS.md](IMPROVEMENTS.md); this file is the
*forward* plan.

## How to work (read before coding)

1. **One commit per independently-revertible change.** Implement → test →
   live-verify → docs → commit. Never batch unrelated fixes.
2. **Docs are a contract** (CLAUDE.md prime directive): every commit that
   touches a covered file updates its doc (`docs/backend/core.md`,
   `patterns.md`, `API.md`, `DATA_MODEL.md`, `frontend.md`) and bumps
   `last-verified`. The PostToolUse hook reminds you; don't skip it.
3. **Verification ladder** per change: targeted pytest → full
   `cd backend && uv run pytest` (~2.5 min, must be green before commit) →
   `cd frontend && npm run build` for any frontend change → **live check**
   against the running app (backend :8000 with `--reload`, frontend :5173) —
   browser via the preview tools for UI, `curl`/python for API. State the
   observed evidence in the commit message.
4. **No attribution trailers in commits.** No Co-Authored-By, no AI mentions.
5. **Schema changes**: bump `SCHEMA_VERSION` in `db.py`, add an idempotent
   `PRAGMA table_info` + `ALTER` in `_apply_schema` (existing pattern), update
   `docs/DATA_MODEL.md`'s version number. Pre-upgrade backups are automatic.
6. **New endpoints**: path-parameter routes like `/api/conversations/{cid}`
   shadow literal paths declared after them — declare literal routes (e.g.
   `/search`) **before** the `{cid}` route.

### Hard-won gotchas (each of these cost real debugging time)

- **This machine has 16 GB RAM. Never run two different large local models
  concurrently** (council with qwen+deepseek froze then crashed the host —
  that's why `model_runtime.fanout_fits_in_memory` exists). Single-model live
  tests are fine; the small `nomic-embed-text` is always safe.
- **Don't insert statements into an `if/elif` chain.** The chat persist path in
  `main.run_chat_to_queue` is `if final and pending / elif final / elif
  error_texts / elif pending`. Splitting it once made the error path overwrite
  every successful answer; the test suite caught it. Append after the chain.
- **`bm25()` can't be used inside an aggregate.** Rank in a subquery, then
  `GROUP BY` outside (see `db.search_conversations`).
- **Test fixtures:** `tests/test_rag.py`'s `_fresh_db` is `@pytest.fixture(autouse=True)`
  — never call it directly. `tests/conftest.py` clears the registry catalog
  cache between tests; any new module-level cache needs the same treatment.
- **Monkeypatched doubles must match async-ness.** `grounding.gather`,
  `rag.retrieve`, `embeddings.embed/embed_one`, `model_runtime.acompletion`
  are all async now — a sync lambda double makes `await` blow up two frames away.
- **Live tests race uvicorn `--reload`.** After editing backend files, wait for
  "Application startup complete" (log at the scratchpad `backend.log`) before
  live-verifying, or you'll test stale code.
- **`main.py` imports modules lazily in places** — `rag`, `embeddings` are
  imported inside endpoints; `model_runtime` is in the top-level import list
  (added 2026-07-02). A silent `except Exception` around a NameError hides the
  bug — check imports when a fire-and-forget helper "does nothing".
- **Duplicate model ids in fan-outs must be seat-labeled** (`base.seat_labels`)
  or their token streams interleave into one corrupted answer.
- **nomic embeddings need task prefixes**; embedding-model changes make stored
  vectors incomparable — that's what `embedding_scheme` + `/api/rag/reindex`
  handle. Never compare vectors across models.

## Done (for orientation — details in IMPROVEMENTS.md and git log)

- **Perf/safety wave** (2026-07-02): model-catalog cache 40 ms, keep_alive,
  RAM-fit sequential fan-out, per-member timeouts, disconnect cancellation,
  Stop button, friendly errors, render throttling + memoized Markdown.
- **RAG series**: nomic prefixes + schemes/reindex, batched async embeddings,
  query rewriting, sqlite-vec + FTS5 narrowing, contextual retrieval,
  LLM reranker + runtime model settings.
- **Track 1**: code-splitting (668 KB initial), Regenerate, auto-titles +
  list timestamps.
- **Track 2**: conversation FTS search (`messages_fts`, `GET
  /api/conversations/search`, "In messages" UI), local vision-model tagging +
  image warning (image path verified end to end with a real PNG),
  per-conversation system prompt + temperature (schema v10, Persona popover).
- **Track 4** (2026-07-04, orchestrated multi-agent build with approve-loops):
  message edit `7f5d1b7` (edit_last on ChatBody + inline edit UI), CLI parity
  `1f8287b` (aidir workflows list/run/watch + rag list/ingest/search), debate/
  self-MoA guards `2fffa49` (seats, timeouts incl. critique phase, RAM waves,
  early-close cancel; complete_text_guarded in research_common), stance
  personas `2d9779d` (optimist/skeptic/devils_advocate/pragmatist in the
  catalog), review-panel fix `4843a25` (panels persisted/rendered by seat).
  Process notes: 2 of 4 submissions rejected once each (fabricated source_url;
  unguarded critique phase) and fixed on resubmit; adversarial review panel
  found the seat-persistence gap.
- **Track 3** (2026-07-03): RAG retrieval eval `a91ffcf` (evals/rag_eval.py,
  hermetic + --live, gate verified to catch broken ranking), workflow starter
  templates `94cc936` (workflow_templates.py, read-only tools only,
  __AUTO_MODEL__ resolution, sidebar install UI), council personas `b016c8f`
  (member_roles seat map → per-seat system prompts, Personas popover, badges).

---

# Track 3 — prove the moat (DONE 2026-07-03 — designs kept for reference)

## 3.1 RAG retrieval eval suite  · effort M · backend/evals lane

**Goal:** the six RAG upgrades can't silently regress. Automate the manual
needle tests used during development.

**Design.** Extend the existing hermetic eval harness (`backend/evals/`):
- New `backend/evals/rag_eval.py` + dataset `datasets/rag_retrieval.jsonl`:
  ~20 items, each `{docs: [{title, text}], query, expect_chunk_contains,
  negative: bool}`. Include: exact-token needles (`ZX-991` style), semantic
  paraphrase needles, follow-up-style queries (feed a `history` field through
  `grounding.rewrite_query` with a mocked model), tag-scoped retrieval, and
  negative controls (query with no answer in corpus → top score below a
  threshold, so we detect over-retrieval).
- Runner: temp DB (`db.DB_PATH` monkeypatch — copy `_fresh_db` fixture
  pattern), ingest with the **fake deterministic embedder** for hermetic runs
  (copy from `tests/test_rag.py::_fake_embedder`) *and* an optional `--live`
  flag that uses real Ollama embeddings for the truthful numbers.
- Metrics: recall@k (needle chunk in top k), MRR, and a regression gate
  (`min_recall`) wired like the existing `RegressionError` flags in
  `evals/run.py`.
- Score both configurations: hybrid-only and hybrid+rerank (rerank mocked in
  hermetic mode).

**Verify:** `uv run python -m evals.run --suite rag` prints a table; a
deliberately broken weight (set `_VECTOR_WEIGHT=0` locally) must fail the gate.

**Pitfalls:** keep it hermetic by default (CI has no Ollama); don't reuse the
app DB; the eval package deliberately imports real `rag.py` — don't fork logic.

## 3.2 Workflow starter templates  · effort S–M · backend lane + tiny UI

**Goal:** the Workflows page shouldn't open on a blank canvas.

**Design.**
- `backend/app/workflow_templates.py`: 3–5 curated workflow definitions as
  plain dicts matching the saved-workflow JSON shape (steps with
  `input_schema`/`output_schema`, no `generated_by: ai_planner` tags so they
  are never sandbox-blocked). Good candidates: *Summarize a URL into
  Knowledge* (web fetch → ai summarize → rag ingest via tool), *Daily digest*
  (web_search → ai synthesize; schedulable), *Review a diff* (input text → ai
  review with typed findings output). Only use existing registered tools —
  check `tools.REGISTRY` names first; mark mutating steps `trust_mutation`
  appropriately and keep them out of templates if possible.
- `GET /api/workflows/templates` (list, static) and
  `POST /api/workflows/templates/{id}/install` → creates a normal saved
  workflow (user can edit/delete). Reuse the existing create path/validation.
- UI: on WorkflowsPage empty state (and a small "Templates" button), list the
  templates with one-click install.
- Tests: install → run with mocked `structured.complete_json`/tools → steps
  execute; template JSON validates against the workflow schema.

**Pitfall:** the workflow engine enforces the mutating-tool trust gate — a
template with a `mutates:true` tool step must be explicitly
`trust_mutation:true` or it will fail scheduled runs.

## 3.3 Council personas (per-seat)  · effort M · backend + UI

**Goal:** connect the existing persona system (`agents/personas/*.md`,
`roles.py` registry used by delegate/team) to council seats — diverse
viewpoints, the thing the Round-9 research says actually helps.

**Design.**
- `ChatBody`/`CompleteBody` gain `member_roles: dict[str, str] | None`
  (seat-index or member-id → role name). `council.py` `_run_member` prepends
  the role's system prompt to its messages when a role is set (roles load via
  the same registry the agent uses — check `app/agents`/`skills.py` for the
  loader; body content is trusted local files, but role bodies from the
  catalog should still go through `security.wrap_untrusted` if imported).
- Persist per-seat roles in council message meta (`memberOrder` already
  exists — add `memberRoles`) so re-expansion shows who played what.
- UI: ParticipantPicker gains an optional persona select per member seat
  (roles from `GET /api/agent/roles`); CouncilMessage shows the role name as
  a badge on each member column.
- **Decision constraint from research:** never claim personas improve
  accuracy; frame as viewpoint diversity. Don't auto-route to a "best
  expert" — user picks.
- Tests: member receives role system prompt; seats without roles unchanged;
  duplicate model + two different roles = two distinct seats (seat labels
  already handle this).

**Verify live:** 2-seat council, same small model twice (safe on RAM),
optimist vs skeptic personas → visibly different member answers.

---

# Backlog — the next track candidates (ordered, with pointers)

1. **Transcript virtualization + App-state split** (P-A2 stage 2,
   IMPROVEMENTS.md): react-virtual over `ChatView` items; move streaming
   state out of App root so token paints stop re-rendering NavRail/
   ConversationList. Do after measuring — throttled paints may be enough.
2. **Conversation branching** (F-1 last piece; edit shipped in Track 4):
   needs a `parent_conversation_id` design — write a mini-design first.
3. **Async SQLite** (P-A4): wrap `db._cursor` call sites in `asyncio.to_thread`
   starting with the chat persist + polled endpoints. Latent today; measure
   before investing.
5. **Slim run polling** (P-A5 remainder): `GET /api/agent/{sid}?since=<step>`
   summary variant; the full log payload grows with the run.
6. **Agent auto-mode + rag_search dead end** (live-sweep finding, 2026-07-04):
   selecting ONLY rag_search for an auto-mode agent run hits the
   sensitive-read gate, and small models then flail to the step limit.
   Security posture is intentional (Round 12) — the OWNER should decide
   whether an explicitly user-selected sensitive tool counts as a narrowed
   safe context (auto-allowlist) or whether the UI should require approve
   mode for such runs. Don't change the gate unilaterally.
7. **Debate reload hydration** (pre-existing, found during Track 4 review):
   `db._hydrate_message` builds the reload panel only for `pattern ==
   "council"`, so persisted debate turns reload without their member panel.
   Small fix: accept debate too (same meta shape).
7. **Default model choice** (UX-8): prefer a warm chat model / last-used
   instead of first-alphabetical (today that's the vision model).
8. **Gateway progress streaming** (F-8): optional member/step events as SSE
   for `/v1/chat/completions` council/workflow routes.
9. **Collapsed-rail tooltips** (UX-4 remainder): icon-only conversation rows
   at narrow widths are indistinguishable — add tooltips/titles.
10. **Release installer**: the .bat/.command launchers bootstrap a git
    checkout; a real release wants a signed installer (Inno Setup/MSIX on
    Windows, notarized .dmg or Homebrew cask on macOS) or a desktop shell
    (Tauri) bundling the built frontend + backend. Prereq: decide whether
    releases vendor Python/Node or keep the winget bootstrap. Owner-level
    decision — design before building.

# Parked on purpose (don't pick these up without new evidence)

- Multi-user/auth (off-moat per Round-7 research), GraphRAG/RAPTOR/ColBERT
  (wrong scale for a personal corpus), more orchestration patterns (nine
  exist; depth over breadth), speculative decoding (Ollama GGUF limitation).
