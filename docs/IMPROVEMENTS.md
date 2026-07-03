<!-- AI-DOC
covers: living product/performance review findings (append-only; new dated section per review)
directive: Append a new dated section per review pass; strike items when fixed
           (link the commit) rather than deleting them.
last-verified: 2026-07-02
-->

# AI Directive — review findings & improvements — 2026-07-02

Reviewer: product/performance audit session (review-only; no code changed).
Method: read `docs/` + `PROJECT_PLAN.md`/`RESEARCH_SYNTHESIS.md`, three deep
code-audit passes (backend perf, frontend perf/UX, orchestration/feature gaps),
plus **live testing** against the running app (backend :8000, frontend :5173,
Ollama 0.30.10 with 4 local models + Ollama Cloud key, on a 16 GB macOS
machine). Latency numbers below are measured, not estimated. Items verified
only by reading code (not profiled/reproduced) are marked **[code-read]**.
Cross-referenced against `docs/GAP_AUDIT.md`, `DEBUG_ORCHESTRATOR_REPORT.md`
and `STABILIZATION_REAL_USECASE_REPORT.md` to avoid re-reporting known items.

> **Testing incident (evidence, not blame):** while exercising a 2-member
> council with two *different* local models (`qwen2.5-coder-7b` +
> `deepseek-coder-v2-lite`) the round produced **zero tokens in 10+ minutes**
> and the machine ultimately crashed from memory exhaustion. Each model works
> fine alone (deepseek direct load: 23 s; single chat: ~2 s warm). This is
> finding P-M1 and it is the single most user-hostile behavior in the app
> today.

## Executive summary (top 5 highest-impact)

1. **Mixed-local-model orchestration is unusable-to-dangerous on real hardware
   (P-M1).** Council/Compare/Group fan out concurrent requests to N distinct
   local models with no RAM-fit check, no per-member timeout, and no
   model-loading feedback. On this 16 GB machine, 2×7B-class members hung
   >10 min and then crashed the host. The flagship differentiator breaks
   exactly where the target user (local-first, one GPU) runs it.
2. **`/api/models` costs 2.4–6.6 s on every call (P-A1).** Every picker,
   page load, and refresh awaits live HTTP to ollama.com (+ OpenRouter +
   provider profiles + remote nodes) **sequentially**, plus 2 settings-table
   reads per cloud model. A 30–60 s TTL cache + `asyncio.gather` turns the
   app's most-hit endpoint from seconds to milliseconds.
3. **Generation cannot be stopped (P-M3 / UX-1).** Chat UI has no Stop button
   (`api.streamChat` takes no AbortSignal), and `/api/complete` — used by
   council/CLI — never checks client disconnect, so abandoned runs keep
   burning GPU server-side. This compounds #1: my cancelled council kept
   thrashing models invisibly.
4. **Models silently unload after ~5 min; next turn eats an 8–23 s cold
   reload (P-M2).** Chat completions never pass `keep_alive`; warming exists
   only as a manual button on the Models page. First-token latency is 0.7 s
   warm vs 12–14 s cold — the difference between "feels local-fast" and
   "feels broken", and nothing tells the user a load is happening.
5. **Token streaming re-renders the whole app per token (P-A2) [code-read].**
   Every SSE token mutates state at the App root and re-renders the full
   transcript, ConversationList, and NavRail; Markdown re-parses per token;
   no memo/virtualization; all pages ship in one >500 kB chunk. Long
   transcripts will degrade visibly.

---

## Performance — app speed

- ~~**P-A1 · `/api/models` is a 2.4–6.6 s hot path**~~ **FIXED** in `65473ec` (cached + parallel; measured 40–54 ms warm) · perf-app · Models
  picker/everywhere + [registry.py:175](../backend/app/registry.py) →
  `list_models()` · **Observed:** `curl` of `/api/models` measured 2.38 s /
  6.63 s / 4.01 s on three consecutive warm calls (15.8 kB payload).
  `list_models()` awaits `ollama.list_local_models()`, then
  `ollama.list_cloud_models(key)` (live ollama.com), then
  `openrouter.list_models`, then `provider_profiles.list_models`, then
  `remote_nodes.list_models` — **sequentially**, no cache. Then
  `cloud_model_enabled()` ([registry.py:56](../backend/app/registry.py)) does
  2 settings-table reads *per model* (~70 queries for 35 cloud models).
  **Fix:** (a) `asyncio.gather` the provider fetches; (b) module-level TTL
  cache (30–60 s) with explicit invalidation on key/model changes and a
  `?refresh=1` escape hatch; (c) read the two settings keys once per call,
  not per model. · **Effort:** S · **Impact:** the single most-called
  endpoint drops from seconds to <50 ms cached / ~1 s uncached; app boot,
  every picker open, and Models page all feel instant.
- **P-A2 · Per-token re-render cascade in the chat transcript** — *stage 1 shipped in `72673a4` (React.memo Markdown + ~20 fps throttled paints); virtualization and App-state split remain open* · perf-app ·
  Chat/Council/Group · [App.tsx:813-area](../frontend/src/App.tsx) `onEvent`
  → `setActive` on every token; [Markdown.tsx](../frontend/src/components/Markdown.tsx)
  has no `React.memo`; no list virtualization anywhere · **[code-read]**
  Every token re-renders the entire transcript (all messages re-run
  ReactMarkdown + highlight.js), plus ConversationList and NavRail because
  ~30 `useState`s live at the App root. At 30–50 tok/s × N council members
  this is O(transcript × token-rate) work. **Fix (staged):** (1) `React.memo`
  on message rows + `Markdown` (only the streaming message re-renders);
  (2) throttle token flushes to ~30–60 ms batches; (3) virtualize the
  transcript (react-virtual) for 100+ message conversations; (4) later, move
  streaming state out of the App root (context split or zustand).
  · **Effort:** S for (1)+(2), M for (3)(4) · **Impact:** smooth streaming on
  long chats; council (N simultaneous streams) benefits most.
- ~~**P-A3 · `/api/diagnostics` takes ~3.8 s**~~ **FIXED** by `65473ec` (rides the catalog cache; measured ~80 ms) · perf-app · first-run banner +
  Dev page · **Observed:** 3.79 s on a healthy system (it live-checks cloud
  providers the same way as P-A1). `FirstRunBanner` awaits it on every app
  mount. **Fix:** reuse the P-A1 cache for the cloud/model checks; return
  fast local checks immediately and stream/lazy-load the slow cloud check;
  banner only needs "ollama reachable + a chat model exists". · **Effort:** S
  · **Impact:** removes a multi-second data fetch from every cold app open.
- **P-A4 · Sync SQLite on the event loop** · perf-app ·
  [db.py:89](../backend/app/db.py) `_cursor()` opens a fresh connection per
  call and blocks the loop; called directly from async handlers throughout
  `main.py` · **[code-read]** Honest caveat: the 2026-06-29 stabilization
  pass hammered `/api/settings` during a 45 s completion and saw no blocking,
  and the DB is tiny (78 messages) — so today this is latent, not felt. It
  becomes real with WAL contention under concurrent council + scheduler +
  gateway traffic. **Fix:** wrap `_cursor` calls in `asyncio.to_thread` (or
  adopt `aiosqlite`) starting with the chat persist path and polled
  endpoints; keep a single cached connection per thread instead of
  open/close per query. · **Effort:** M · **Impact:** insurance against
  event-loop stalls as usage grows; cheaper per-query overhead.
- **P-A5 · Polling runs regardless of visibility / page** — *visibility gating shipped in `fd068b9`; slim run-poll payloads still open* · perf-app ·
  [MemoryPanel.tsx:58](../frontend/src/components/MemoryPanel.tsx) polls
  `/api/models/loaded` every 4 s; [WorkflowsPage.tsx:150](../frontend/src/components/WorkflowsPage.tsx)
  ticks every 1 s; agent page polls ~1.5 s · **[code-read]** Polls continue
  when the tab is hidden. Agent/run polls also return the **full run log**
  each time ([main.py:3161](../backend/app/main.py) `one_run` returns the
  whole record) — payload grows with the run. **Fix:** gate intervals on
  `document.hidden`; add a `?since=<step>` or summary variant for run polls.
  · **Effort:** S · **Impact:** less battery/network noise; run polling stays
  O(1) instead of O(run length).
- ~~**P-A6 · One >500 kB JS chunk, no route splitting**~~ **FIXED** in `86d56c3` (React.lazy pages; 1.0 MB → 668 KB initial) · perf-app ·
  [vite.config.ts](../frontend/vite.config.ts), [App.tsx:17-26](../frontend/src/App.tsx) ·
  All pages (SettingsPage alone is 3213 lines) import eagerly; Vite's own
  build warning confirms the chunk size (also noted in PROJECT_PLAN round
  logs). SettingsPage additionally fires ~8 fetches on mount for sections the
  user may never open. **Fix:** `React.lazy` per page + `manualChunks` for
  markdown/highlight; lazy-load Settings section data on first expand.
  · **Effort:** S–M · **Impact:** faster first paint; Settings opens without
  8 upfront requests.
- **P-A7 · Conversation list refetched after every send; `/api/settings`
  re-derives key status via PBKDF2/decrypt per call** · perf-app ·
  [App.tsx:853](../frontend/src/App.tsx); [config.py:231](../backend/app/config.py) ·
  **[code-read]** Both are small today (settings measured 61 ms) but are
  easy wins: only refresh the list when a title/new-conversation actually
  changed; cache `provider_key_status()` for ~60 s. · **Effort:** S ·
  **Impact:** minor latency + battery wins, fewer moving parts.

## Performance — model inference speed

- ~~**P-M1 · No RAM-fit guardrail or per-member timeout for multi-model
  fan-out**~~ **FIXED** across `172ca3e` (per-member timeout), `4d7a84a` (early-close cancellation), `f261372` (RAM-fit check + sequential fallback with a status event; verified: the qwen+deepseek pair that crashed now runs sequentially), and `1cbe002` (loading hint) · perf-model + bug · Council/Group/Compare ·
  [council.py:81-91](../backend/app/patterns/council.py) fires
  `asyncio.create_task` per member and waits until **all** finish — no
  timeout, no fit check · **Observed:** members `qwen2.5-coder-7b` (5.1 GB)
  + `deepseek-coder-v2-lite` (~9 GB) on 16 GB RAM → 0 tokens in 10 min,
  Ollama `/api/ps` empty mid-run (load thrash), then a machine-level crash.
  Each model individually: 23 s load, ~2 s answers. Same-model council
  completes in 10.6 s. Prior stabilization report corroborates: Ollama's
  HTTP API is fully unresponsive during a cold load (>150 s observed).
  **Fix (layered):** (a) before fan-out, compare member model sizes
  (`/api/tags` size field) against available RAM (Ollama exposes loaded
  sizes via `/api/ps`); if they can't co-reside, **run members sequentially**
  and emit a status event ("running members one at a time — models don't fit
  in memory together"); (b) add `asyncio.wait_for` per member (configurable,
  e.g. 120 s) so the judge proceeds with partial answers instead of hanging;
  (c) surface a "loading model X…" status event when first-token latency
  exceeds a threshold; (d) in the picker, warn when a selected panel exceeds
  RAM. · **Effort:** M · **Impact:** the moat feature (council/compare)
  becomes *usable* on the hardware the product targets; no more hangs or
  crashes.
- ~~**P-M2 · No `keep_alive` management on the chat path**~~ **FIXED** in `95f34ba` (keep_alive 30m) + `1cbe002` (loading hint) · perf-model · all patterns ·
  [registry.py:213-221](../backend/app/registry.py) `resolve()` passes
  `num_ctx` but not `keep_alive`; warm/load exists only as the manual
  endpoint [main.py:3487](../backend/app/main.py) · **Observed:** warm first
  token 0.72–1.18 s; after Ollama's default ~5 min idle unload, the same
  request costs 12–14 s (and 7.6 s midway through my tests after an
  eviction). Nothing in the UI indicates a load is happening. **Fix:** pass a
  configurable `keep_alive` (e.g. "30m", settings-exposed) on local
  completions; optionally auto-warm the last-used model on backend start;
  emit the "loading model…" status from P-M1(c). · **Effort:** S ·
  **Impact:** eliminates the most common "why is it suddenly slow" moment —
  10× first-token difference.
- ~~**P-M3 · `/api/complete` never cancels on client disconnect**~~ **FIXED** in `4d7a84a` (disconnect check + member-task cancellation) · perf-model
  + bug · CLI + council testing path ·
  [main.py:3560-3561](../backend/app/main.py) — handler takes no `Request`,
  so unlike `/api/chat` (which checks `is_disconnected()`), a closed
  connection leaves the pattern pulling tokens from Ollama until completion ·
  **Observed:** my killed 2-min council client left the server thrashing;
  the *next* run queued behind invisible work for 10 minutes. **Fix:** mirror
  the `/api/chat` disconnect check (take `request: Request`, stop pulling and
  cancel member tasks on disconnect). Also cancel still-running member tasks
  when the pattern generator is closed. · **Effort:** S · **Impact:** no
  orphaned GPU burn; retries after a cancel behave predictably.
- **P-M4 · One global `num_ctx=8192` for every local model** · perf-model ·
  [config.py:22](../backend/app/config.py), [registry.py:220](../backend/app/registry.py) ·
  **Observed:** `/api/ps` confirms every model loads with an 8192 context.
  Constant `num_ctx` is good (no reload thrash from varying it), but it
  over-allocates KV for quick tool calls and under-uses long-context models;
  there's no per-model or per-conversation override, and `num_predict` is
  never set (structured/decide calls can run long). **Fix:** per-model
  `num_ctx` in settings with the global as default; set `num_predict` caps
  on `structured.complete_json`/`decide` calls where outputs are small
  JSON. · **Effort:** S · **Impact:** lower memory per loaded model (helps
  P-M1 co-residency), bounded worst-case latency on agent/workflow steps.
- ~~**P-M5 · Structured-output retries are unpinned**~~ **PARTLY FIXED** in `c94feb5` (temperature=0); Ollama format:json and num_predict caps remain open ·
  perf-model · [structured.py:109-131](../backend/app/structured.py) ·
  **[code-read]** `complete_json` retries up to 2× on validation failure,
  resending the full context each time, with no `temperature` set (LiteLLM
  default ~0.7 → nondeterministic retries) and no Ollama-side JSON format
  constraint (`response_format json_object` is only effective on
  OpenAI-style routes). Agent loop = 2 model calls per step (decide +
  arg-fill). **Fix:** `temperature=0` (or 0.1) for all structured calls;
  pass Ollama's native `format: json` via LiteLLM for the arg-fill call;
  consider skipping arg-fill for zero-arg tools (`finish`, etc.).
  · **Effort:** S · **Impact:** fewer retries on small local models → fewer
  wasted full-context generations; agent steps get cheaper.
- **P-M6 · Embeddings/RAG: healthy** · positive finding · **Observed:**
  ingest with real 768-dim embeddings ~1.0 s, hybrid search
  (vector+lexical+rerank fields present) 120 ms. Context budgeting also
  works as advertised — the `context_budget` status frame showed correct
  window/reserve/trim numbers on every request. No action needed; noted so
  future audits don't re-open it.

## Feature improvements & gaps

- ~~**F-1 · No stop / regenerate / edit-message in chat**~~ **FIXED** — Stop `cad0ba4`, Regenerate `964dd73`, Edit `7f5d1b7`; only branching remains (separate design) · feature · Chat
  header + [api.ts](../frontend/src/api.ts) (`streamChat` has no
  AbortSignal; only agent/workflow have cancel endpoints) · **Observed:**
  once Send is pressed there is no way to stop a 14 s (or 10 min, see P-M1)
  generation, retry an answer, or edit a prior message — table stakes in
  every peer app. Backend already stops on disconnect for `/api/chat`, so
  Stop is mostly UI wiring. **Fix:** AbortController + Stop button (S);
  "Regenerate" = resend last user message dropping the last assistant
  message (S); message edit/branch later (M). · **Effort:** S–M ·
  **Impact:** removes the most common everyday frustration; also the escape
  hatch for P-M1/P-M2 waits.
- ~~**F-2 · Vision models are installed but images can't be sent**~~ **RESOLVED** in `c750a52` — the send path already worked (verified live: red-square PNG → Qwen2.5-VL answered 'Red'); local vision tagging + a non-vision warning were the real gaps · gap ·
  Chat attachments · `Qwen2.5-VL-7B` is in the picker; attachments do text
  extraction only; backend `structured.user_content(text, images)`
  ([structured.py:44](../backend/app/structured.py)) already builds
  multimodal parts **[code-read]** · A user who pulled a VL model gets no
  benefit and no explanation. **Fix:** allow image attachments for
  `vision`-tagged models (route_tags already exist), pass base64 image parts
  through single_chat; grey out with a tooltip otherwise. · **Effort:** M ·
  **Impact:** unlocks an entire modality the app already half-supports.
- ~~**F-3 · No full-text conversation search**~~ **FIXED** in `e49085a` (messages_fts + /api/conversations/search + 'In messages' UI) · gap · ConversationList
  search box filters **titles client-side only**
  ([ConversationList.tsx:20](../frontend/src/components/ConversationList.tsx));
  no search endpoint exists (checked OpenAPI: 110 endpoints, none search
  messages) · Titles are first-message prefixes (see UX-4), so old content
  is effectively unfindable. **Fix:** SQLite FTS5 over `messages.content` +
  `GET /api/conversations/search?q=`; surface in the existing search box.
  · **Effort:** M · **Impact:** high-value retention feature; pairs with
  auto-titles.
- ~~**F-4 · No per-conversation system prompt or sampling controls**~~ **FIXED** in `a3bc009` (schema v10, PUT /api/conversations/{cid}, Persona popover) · gap ·
  Chat · Only a global "response profile" exists
  ([main.py:62](../backend/app/main.py)); no temperature/top_p/max_tokens
  anywhere in UI or `ChatBody` **[code-read]** · Power users (the stated
  audience) expect at least a system-prompt override per conversation and a
  temperature slider; personas exist for agents but not plain chat. **Fix:**
  optional `system_prompt` + `temperature` on `ChatBody`/conversation row,
  small popover in the chat header; validate params per provider so LiteLLM
  doesn't silently drop them. · **Effort:** M · **Impact:** basic control
  users expect; also enables "persona chat" cheaply.
- ~~**F-5 · CLI lacks workflows and Knowledge/RAG**~~ **FIXED** in `1f8287b` · gap · `cli/` ·
  `aidir --help` shows chat/council/group/agent/team/memory/gateway/sessions
  — but no `workflows` (list/run/watch) and no `rag`/`knowledge`
  (ingest/search) despite both having stable APIs. **Fix:** thin wrappers
  over existing endpoints, reusing the run-polling renderer the agent
  command already has. · **Effort:** S–M · **Impact:** CLI parity for the
  two remaining major surfaces; scriptability (cron a workflow from shell).
- ~~**F-6 · No workflow starter templates**~~ **FIXED** in `94cc936` · gap · Workflows page starts
  empty; the AI planner exists but a blank canvas + planner prompt is the
  only path · **Fix:** 3–5 shipped templates (summarize-URL-to-memory,
  daily-digest via web search, code-review-a-diff) seeded via the existing
  workflow JSON format, one click to clone. · **Effort:** S · **Impact:**
  demonstrates the typed-pipeline moat instead of asking users to invent it.
- ~~**F-7 · Council/Group have no per-seat persona binding**~~ **FIXED for council** in `b016c8f` (group room personas still open) · feature ·
  Personas exist for agent/team (`agents/personas/*.md`) but council members
  are bare model ids; research notes (Round 9) call personas the
  viewpoint-diversity lever, yet the flagship diversity pattern can't use
  them. **Fix:** optional persona per member seat in ParticipantPicker →
  prepend persona system prompt per member. · **Effort:** M · **Impact:**
  differentiates council beyond "same prompt, N models"; aligns with the
  strategy doc.
- **F-8 · Gateway multi-agent routes return only final text** · gap ·
  [gateway/main.py routes](../backend/app/main.py) · **[code-read]** External
  OpenAI-style clients calling a `council` route get silence until the
  judge finishes (member progress isn't translated to SSE chunks). Fine for
  MVP; worth a "progress as reasoning tokens" option later. · **Effort:** M
  · **Impact:** niche today; matters as gateway adoption grows.

## UX / friction / bugs

- ~~**UX-1 · Duplicate council members silently merge**~~ **FIXED** in `172ca3e` (seat-keyed members; also adds the P-M1 per-member timeout, default 180 s) · bug ·
  [council.py:80](../backend/app/patterns/council.py) `answers = {m: "" for
  m in members}` keys by model id · **Observed:** council with
  `[qwen, qwen]` produced interleaved tokens under one source and the judge
  saw a single (corrupted, token-interleaved) panel answer; `done` fired
  twice into one stream. Picking the same model twice (a legitimate
  self-consistency setup) is silently broken. **Fix:** key members by seat
  index (`member-0:model_id`), label sources accordingly. · **Effort:** S.
- ~~**UX-2 · Raw LiteLLM/provider error strings shown to users**~~ **FIXED** in `8589319` · UX ·
  Chat error events · **Observed:** chatting with `gpt-4o` and no key
  streams `litellm.InternalServerError: OpenAIException - Missing
  credentials… workload_identity, admin_api_key…` into the transcript. The
  fix is one mapping layer: missing-key → "No OpenAI API key configured —
  add one in Settings → Providers" with a link; keep the raw text behind a
  details toggle. Same treatment for model-not-found and Ollama-down.
  · **Effort:** S · **Impact:** first-run trust; errors become actionable.
- ~~**UX-3 · Empty message is accepted and sent to the model**~~ **FIXED** in `7d83852` · bug ·
  [main.py:349](../backend/app/main.py) `ChatBody.content` has no
  min-length; **Observed:** POST with `content:""` streamed a context
  budget and invoked the model. UI Send should disable on empty; backend
  should 400. · **Effort:** S.
- ~~**UX-4 · Conversation titles are raw first-message prefixes; no
  timestamps**~~ **MOSTLY FIXED** in `de179dd` (auto-titles + relative timestamps); collapsed-rail tooltips still open · UX · ConversationList · **Observed:**
  four identical "bring the Tools you have access…" rows; no dates; at
  narrow widths the list collapses to identical icon-only speech bubbles —
  indistinguishable. **Fix:** cheap auto-title after first exchange (one
  small-model call — good use for model routing), relative timestamps in
  the row, tooltip titles on the collapsed rail. · **Effort:** S–M.
- ~~**UX-5 · Nothing indicates a model is loading**~~ **FIXED** in `1cbe002` (composer hint after 5 s with no tokens; browser-verified on a real cold load) · UX · Chat/Council ·
  **Observed:** 12–14 s of dead air on a cold model (and minutes under
  P-M1) with only a static "Thinking…" state; `/api/health` even flaps
  red during loads (per stabilization report). One status event when
  first-token exceeds ~3 s ("Loading qwen2.5-coder-7b into memory…") would
  reframe the entire wait. Pairs with P-M1(c)/P-M2. · **Effort:** S.
- ~~**UX-6 · First-run diagnostics never refresh**~~ **FIXED** in `61874a6` · UX ·
  [FirstRunBanner.tsx:17](../frontend/src/components/FirstRunBanner.tsx)
  fetches once on mount **[code-read]** — if the user starts Ollama after
  opening the app, the warning sticks until manual reload (banner has a
  re-check button, but it doesn't self-heal). Re-poll on visibility change
  or after Settings saves. · **Effort:** S.
- ~~**UX-7 · "Research — Co-STORM scaffold" is unexplained jargon**~~ **FIXED** in `61874a6` · UX ·
  NavRail · **Observed** in the nav; every other entry has a plain-language
  subtitle ("Many models, one judge"). Rename the subtitle ("AI-led
  collaborative research (experimental)") and add an in-page explainer.
  · **Effort:** S.
- **UX-8 · Default model selection is arbitrary** · UX · Chat header ·
  **Observed:** fresh view defaults to `Qwen2.5-VL-7B` (first local chat
  model alphabetically-ish) — a vision model — rather than the best general
  chat model or last-used-anywhere. Prefer: smallest warm chat model, else
  last used. · **Effort:** S.

## Recommended next steps (ranked)

1. **Cache + parallelize the model catalog (P-A1, with P-A3 riding along).**
   Small, self-contained, and felt on literally every page open and picker
   click. *This is the single best first move* — an afternoon of work that
   changes the perceived speed of the whole app.
2. **Make local orchestration safe: RAM-fit check + sequential fallback +
   per-member timeout + "loading model…" status (P-M1 + UX-5).** The most
   important fix by product impact — council/compare currently hang or
   crash the exact hardware profile this product is for. Do it before any
   new orchestration features.
3. **Stop-generation end to end: UI Stop button + AbortSignal, and
   disconnect-cancel on `/api/complete` (F-1 + P-M3).** Small effort, and
   it's both a top UX gap and the mitigation valve for #2.
4. **`keep_alive` on chat completions + optional startup warm (P-M2), and
   `temperature=0` + Ollama `format:json` + `num_predict` caps on structured
   calls (P-M4/P-M5).** A few lines each; directly moves first-token and
   agent-step latency.
5. **Streaming render efficiency: memoize Markdown/message rows + batch
   token flushes; lazy-load routes (P-A2 + P-A6).** Keeps long chats and
   council streams smooth; do memo+throttle first, virtualization later.
6. **Error humanization + empty-input guard + duplicate-member fix + auto
   titles (UX-1..4).** A "polish sprint" of S-effort items that together
   change first-session trust more than any single feature.
7. **Feature bets, in order: image input for vision models (F-2), FTS
   conversation search (F-3), per-conversation system prompt/temperature
   (F-4), CLI workflows+RAG (F-5), workflow templates (F-6).** Each is
   independently shippable in its own lane per CLAUDE.md conventions.

Rationale for the weighting: #1 and #5 make the *app* faster; #2–#4 make the
*models* respond faster (or stop them from appearing broken); #6–#7 repair and
add the high-value features users hit in their first hour. Items already
covered by `docs/GAP_AUDIT.md`, the roadmap, or the two prior report files
were deliberately not repeated here.

---

# RAG upgrade series — 2026-07-02 (follow-up to the review)

All six recommendations from the RAG assessment were implemented, one commit
each, full suite green after every step (467 backend + 59 CLI tests at the end):

1. `4e22a9e` — **Nomic task prefixes + per-document embedding schemes.**
   `search_document:`/`search_query:` prefixes (the model card's requirement we
   were violating), scheme tracking per document (schema v7), scheme-aware
   retrieval, and `POST /api/rag/reindex`. Live: 2 stale docs re-embedded in 1.7 s.
2. `e7862ef` — **Batched + async embeddings end to end.** Ollama `/api/embed`
   (32 inputs/request, legacy fallback), async `embed/ingest/retrieve/gather`
   and `rag_search`; large ingests no longer freeze the event loop. Live: 40
   chunks in 3.3 s via two requests.
3. `8f90af6` — **Standalone-query rewriting for grounded follow-ups.** One
   temperature-0 call on the chat model, fail-open, `AIDIR_RAG_QUERY_REWRITE=0`
   to disable. Live: a keyword-free cost follow-up retrieved the right doc at 0.79.
4. `910c0c2` — **sqlite-vec KNN + FTS5 candidate narrowing** above
   `RAG_SCAN_LIMIT` (400) chunks, with graceful fallback when the extension
   can't load. New dep `sqlite-vec` (MAINTENANCE.md). Live: needle query over a
   456-chunk corpus answered in 0.13 s through the index path.
5. `9d0308f` — **Opt-in contextual retrieval at ingest** (Anthropic-style chunk
   contexts, embedded + lexically indexed, original text still shown; schema v8).
   Live: refund query hit the chunk via its generated context.
6. `60bc31f` — **Opt-in LLM reranker + runtime RAG model settings** (embed /
   reranker / chunk-context models persist via `PUT /api/settings`; Knowledge
   page gains a Retrieval-settings card with stale-count + one-click reindex).

Still open from the assessment: nothing — remaining RAG ideas (GraphRAG/RAPTOR,
late chunking, ColBERT) were deliberately rejected as wrong-fit for a local
personal corpus at this stage.
