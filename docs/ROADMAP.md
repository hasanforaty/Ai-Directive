<!-- AI-DOC
covers: docs/ROADMAP.md, README.md roadmap section, cross-session planning
directive: Keep this roadmap current when priorities, phase boundaries, or
           cross-AI ownership rules change. Update README's public roadmap when
           user-visible milestones move.
last-verified: 2026-06-28
-->

# Roadmap And Work Order

This is the active coordination plan for the next phases. It is intentionally
more operational than `docs/STATUS.md`, which is historical background.

## Current Baseline

Already merged:

- CI + security gate.
- Evaluation harness for single vs council/group/team comparisons.
- File-backed agent roles and reviewed starter role catalog.
- File-backed agent skills, `use_skill` progressive disclosure, Settings UI, and
  reviewed starter skill catalog.
- Quarantined GitHub role/skill import review pipeline with Settings preview +
  install UI.
- OpenRouter provider support with encrypted key plumbing, live model discovery,
  free/default-on policy, paid/vision default-off policy, Cloud tab filters, and
  LiteLLM/OpenAI-compatible routing.
- AgentRouter provider support with encrypted `AGENT_ROUTER_TOKEN` plumbing,
  curated gateway catalog, paid/default-off activation, and
  LiteLLM/OpenAI-compatible routing, plus diagnostics for AgentRouter
  `unauthorized_client_error` preflight failures.
- Remote AI Directive nodes design: context ownership, node API, token flow,
  model-id scheme, CLI behavior, security boundaries, full implementation,
  Settings UI, serving-node share panel, CLI display, token rotation, and usage
  telemetry documented in [REMOTE_NODES.md](REMOTE_NODES.md).
- Remote Nodes V2 hardening: per-node timeout/request-size limits, persisted
  latency/model-count checks, serving warnings, and safe audit events for
  controller/node activity without prompt bodies or tokens.
- Settings workspace section rail, direct primary section content, collapsed
  secondary catalogs/import panels, response profile control, and provider key
  management; Models → Cloud provider chips and high-contrast inactive toggles.
- Usage telemetry for chat, CLI, and remote-node streams: provider exact tokens
  are captured from LiteLLM streams when available, estimates remain as fallback,
  and ChatView shows per-message plus conversation-level totals.
- Provider route clarity for duplicate upstream models across direct providers,
  OpenRouter, AgentRouter, local Ollama, and remote nodes: backend rows expose
  `route_tags`, the model picker has route filters, and Models → Cloud shows
  route decision badges without auto-rerouting or merging ids.
- Workflow generated-code safety: AI-planned Python steps are tagged, sandbox
  status is visible in the Workflows UI, and generated code is blocked from host
  fallback unless explicitly allowed for that run.
- MCP catalog trust gate: recommended servers require explicit trust
  confirmation, install disabled, and must be enabled separately before
  unsandboxed host code starts.
- Dev status and live provider smoke: `/api/dev/status` and the Dev page show
  server diagnostics/test commands, while `/api/dev/provider-smoke` runs
  one selected completion check with classified failures and paid-route opt-in.
- Evaluation harness expansion: negative-control dataset, stable JSON/Markdown
  reports, repeatable presets, and regression-aware verdicts.
- MCP catalog, RAG phase 1, web grounding, workflows, agent/team pipeline.

The only untracked project file currently expected in the main checkout is
`DEBUG_ORCHESTRATOR_REPORT.md`, produced outside this lane. Do not stage it
unless the user explicitly asks.

## Provider Namespace Policy

When the same upstream model is available through multiple providers, keep each
route as a distinct model id. Example: a direct Anthropic Claude id, an
OpenRouter Claude id, and an AgentRouter Claude id must remain separate because
pricing, credits, rate limits, outages, logging, and request routing differ.
The UI should make the provider/gateway obvious instead of merging the rows.

## Gap Source

The authoritative implementation/product gap list is
[GAP_AUDIT.md](GAP_AUDIT.md), especially its **Open Gaps** section. This roadmap
turns those gaps plus requested future improvements into a work order. When a
gap closes, move it out of `GAP_AUDIT.md`'s open list and update this order in
the same change.

## Recommended Order

### 1. Debug Orchestrator Report Triage

Goal: consume `DEBUG_ORCHESTRATOR_REPORT.md`, classify findings, and fix issues
one by one.

Scope:

- Read the report only after the user says it is ready.
- Split findings into independent fixes.
- Use one worktree per fix when files do not overlap.
- Prefer bugs/security/regression fixes over polish.

Owner/worktree: multiple small fix worktrees after triage.

### 2. Agent/Workflow Usage Rollup

Goal: extend usage summaries beyond chat conversations.

Scope:

- Propagate usage through agent/team/workflow model-call loops.
- Summarize token usage on agent and workflow run detail views.
- Keep chat/CLI exact-token support as the reference contract.

Owner/worktree: agent/workflow telemetry worktree after remote-node hardening.

### 3. Shared Picker Provider Filters

Goal: make the chat/council/group/agent model picker easier to use when cloud
catalogs contain hundreds of gateway models.

Scope:

- Add provider filter chips/search facets inside the shared `ModelSelector`.
- Keep the existing route filters (`Free/local`, `Gateway`, `Tools`, etc.).
- Reuse provider counts/labels from Models -> Cloud where practical.
- Avoid hiding selected models when filters change; make active selection clear.

Owner/worktree: frontend picker polish worktree.

### 4. Group Room V2

Goal: make Group behave like a real multi-model room instead of a sequential
critique chain or council-style answer picker.

Scope:

- Run same-round participant replies in parallel from the prior transcript plus
  the latest user message; do not let participant B see participant A's answer
  until the next user turn.
- Persist each participant reply as room memory so later turns include the full
  prior room transcript.
- Replace the default Branch/Compare presentation with a conversation-first room
  UI: speaker bubbles, round separators, clear streaming state per participant,
  and compare only as an optional inspection affordance if still useful.
- Keep usage chips per participant and preserve export/reload behavior.
- Add regression tests proving participant prompts for the same round do not
  include other same-round replies.

Owner/worktree: group-room-v2 full-stack worktree.

### 5. Chat Controls Drawer And Memory UI

Goal: consolidate chat-time options into a single composer control similar to
OpenRouter's chat tools panel.

Scope:

- Move Docs/Web toggles and future chat options into a compact tools drawer
  shared by Chat, Council, and Group.
- Show Web Search, Web Fetch, Documents, Council/Fusion-style compare,
  Subagent/Agent delegation, and response/profile controls when available.
- Wire Council to the existing backend grounding flags; define Group grounding as
  one shared retrieved context block given to every participant in the parallel
  round.
- Add user-facing chat memory controls on top of the existing backend context
  builder: e.g. automatic, last N messages, summary on/off, or per-chat budget.
- Make defaults obvious and keep advanced controls out of the main composer row.

Owner/worktree: chat UX worktree after picker polish.

### 6. Grounding Citation And Document Title Polish

Goal: make grounded answers and source chips less confusing.

Scope:

- Let pasted Knowledge documents have an explicit title; avoid repeated
  `untitled` chips where possible.
- Decide whether grounded answers should include textual `References: [n]` or
  rely on source chips, then make the prompt/UI consistent.
- Improve local-model grounding behavior when citations are requested but the
  model omits bracket references.
- Tighten web-grounded answer prompts so title/quote-style questions prefer the
  exact retrieved source title instead of paraphrasing it.
- Keep source chips visible for docs/web/error states.

Owner/worktree: grounding UX/backend prompt worktree.

### 7. Automatic Bundled Web Search

Goal: make Web grounding work out of the box for normal installs whenever the
runtime can start the bundled local search service.

Scope:

- Start/configure bundled SearXNG automatically for Docker/full-app installs.
- For local `./dev.sh`, either start the search profile when Docker is available
  or show a one-click/one-command Dev action.
- Set the correct backend `AIDIR_SEARXNG_URL` automatically for in-compose vs
  host-dev modes.
- Surface clear Settings/Dev diagnostics only when auto-start is unavailable or
  the service is unhealthy.
- Keep web access local-first and self-hosted by default.

Owner/worktree: web bootstrap + diagnostics worktree.

### 8. Dev Service Health Dashboard

Goal: make the Dev page the single place to see whether every optional or
required local service is healthy, and how to reach it.

Scope:

- Add explicit health cards/checks for backend, frontend proxy, Ollama, bundled
  SearXNG, SQLite, embeddings/RAG readiness, Docker sandbox, MCP servers, remote
  node serving, configured remote nodes, and cloud-provider preflight status.
- Include the service URL and a "go to page" link when the service has a useful
  local UI or endpoint, for example SearXNG's search page, Ollama host,
  Settings sections, Knowledge, Models, or Remote Nodes.
- Distinguish required, optional, disabled, unhealthy, and not-configured states
  so users do not treat intentionally disabled services as failures.
- Let health checks be lightweight by default; keep live paid-provider/model
  calls behind the existing explicit smoke-test action.

Owner/worktree: dev diagnostics worktree, likely paired with bundled web search.

### 9. Knowledge File Ingestion

Goal: let users add PDFs and local files to the persistent Knowledge/RAG corpus,
not only attach them to one chat turn.

Scope:

- Add Knowledge-page file upload for PDF, DOCX, XLSX, Markdown, plain text, and
  other safe text-like files.
- Reuse or centralize the existing chat-attachment extractors so extraction
  behavior is consistent across Chat and Knowledge.
- Store useful titles/source metadata for uploaded files, show ingestion
  progress/errors, and make citations use human-readable document names.
- Add backend and UI coverage for unsupported files, empty extraction, oversized
  files, and successful retrieval from uploaded PDFs/files.

Owner/worktree: RAG ingestion worktree after citation polish, unless manual
testing shows file-based Knowledge is blocking.

### 10. API Docs Mechanical Verification

Goal: make endpoint docs mechanically checkable.

Scope:

- Split compressed method/path rows into exact route rows where needed.
- Add a small route-vs-doc check for `@app.*("/api/...")`.
- Keep API docs useful for humans, not only machines.

Owner/worktree: docs/backend test worktree.

### 11. Curated Role/Skill Source Expansion

Goal: build on the already-merged GitHub role/skill import review pipeline with
reviewed remote source lists.

Scope:

- Add curated source lists for useful GitHub role/skill repositories.
- Review entries before they become one-click suggestions.
- Keep quarantine/preview/install approval in the existing pipeline.
- Never execute repo code as part of discovery/import.

Owner/worktree: role/skill catalog worktree.

## Parallel Work Rules For Upcoming Phases

- Use a new worktree for every independent phase or fix.
- A full-stack feature owns its API contract (`frontend/src/api.ts` and
  `frontend/src/types.ts`) in the same branch as the backend endpoint.
- Pure UI polish can run in parallel only when it consumes existing endpoints.
- Do not let two sessions edit the same route, table, or shared type at once.
- Merge only after relevant tests/builds pass; leave unrelated untracked files
  untouched.

## Recommended Immediate Start

Resume **Debug Orchestrator Report Triage** once the user says the report is
ready. If the report is not ready, continue manual product testing and prioritize
the next independent implementation phases in this order: **Shared Picker
Provider Filters**, **Group Room V2**, **Chat Controls Drawer And Memory UI**,
then **Grounding Citation And Document Title Polish**. Start **Automatic Bundled
Web Search** and the **Dev Service Health Dashboard** together if web grounding
remains a high-friction setup step during testing.
