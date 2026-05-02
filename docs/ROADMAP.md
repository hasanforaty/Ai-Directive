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
- Custom provider profiles: declarative OpenAI-compatible provider JSON import,
  encrypted key plumbing, paid/default-off activation, and AgentRouter supplied
  as `provider-profiles/agentrouter.json` instead of built-in code.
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
  OpenRouter, imported custom providers such as AgentRouter, local Ollama, and remote nodes: backend rows expose
  `route_tags`, the model picker has route filters, and Models → Cloud shows
  route decision badges without auto-rerouting or merging ids.
- Group Room V2: same-round participants answer in parallel from the same room
  transcript snapshot, prior round replies become shared room memory on the next
  user turn, and the UI shows all speakers in a room-style round by default with
  Compare as an optional inspection view.
- Shared chat tools popover: Chat, Council, and Group expose Docs/Web grounding
  from one compact header control, and Group receives one shared retrieved
  context block across all parallel participants with persisted source chips.
- Shared model picker provider filters: Chat, Council, Group, and Agent pickers
  keep the existing type/route filters and add provider chips with counts plus a
  notice when selected models are hidden by active filters.
- Grounding citation/title polish: pasted Knowledge documents no longer fall
  back to `untitled` when the first line can name them, and grounded prompts now
  discourage standalone References sections while asking for exact retrieved
  titles/names on exact-field questions.
- Dev service health dashboard: `/api/dev/status` and Dev page now list
  backend, Ollama, SearXNG, SQLite, sandbox, MCP, remote-node, and cloud-key
  status with service links where available.
- Agent/workflow usage rollups: agent steps, delegated/team sub-steps, and
  model-bearing workflow steps persist estimated usage in existing JSON logs;
  API responses and UI detail/history views expose run-level summaries.
- Automatic bundled web search: Docker compose starts SearXNG with the app and
  uses the internal service URL by default; `./dev.sh` starts the same service
  for local hot-reload dev when Docker is available and exports the localhost
  URL for the backend process.
- Knowledge file ingestion: the Knowledge page accepts persistent uploaded
  files in text-like formats plus PDF/DOCX/XLSX, reusing the chat attachment
  extraction path, preserving filename/source metadata, and covering unsupported
  files with backend tests.
- API docs mechanical verification: `docs/API.md` now uses exact method/path
  rows for FastAPI routes, and `backend/tests/test_api_docs.py` fails if a
  concrete `/api` route is missing from the docs.
- Curated role/skill source expansion: reviewed starter catalogs now include
  API-contract, provider-routing, RAG-ingestion/curation, release-readiness, and
  bug-reproduction entries with GitHub provenance metadata. External GitHub
  markdown still goes through quarantine/preview/install and is never executed.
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
OpenRouter Claude id, and an imported AgentRouter profile id must remain separate
because pricing, credits, rate limits, outages, logging, and request routing differ.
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

### 2. Chat Memory, Composer Tools, And Queued Steering

Status: implemented in `codex/chat-composer-tools`.

Goal: keep chat options near the input, expose memory controls, and allow a user
to prepare the next message while the current answer is still streaming.

Scope:

- Move the shared Tools popover from the header into the composer so Chat,
  Council, and Group all expose Docs/Web/memory next to the message input.
- Add user-facing chat memory controls on top of the existing backend context
  builder: automatic rolling summary, last N messages, or current-turn-only.
- Add one editable queued message while a response streams; it auto-sends after
  the active turn completes and can be edited/cancelled before then.
- Add future Web Fetch, Council/Fusion-style compare, Subagent/Agent delegation,
  and response/profile controls when their backend contracts are ready.
- Make defaults obvious and keep advanced controls out of the main composer row.

Owner/worktree: `codex/chat-composer-tools`.

### 3. No-Docker Desktop First-Run Launcher

Status: implemented in `codex/first-run-launcher`.

Goal: let a new local user start the app without Docker or manual server wiring.

Scope:

- `python3 scripts/launch.py` installs missing backend/frontend app deps, starts
  native Ollama if available, starts backend + frontend, and opens the browser.
- `AI Directive.command` provides a macOS double-click wrapper.
- Web search is disabled by default in this path unless `AIDIR_SEARXNG_URL` is
  already configured or the user passes `--with-search` to start SearXNG via
  Docker Compose.

Owner/worktree: `codex/first-run-launcher`.

### 4. API Docs Mechanical Verification

Goal: close the remaining issue-finder gap by making API docs exact enough for
CI to verify against FastAPI route registration.

Scope:

- Split compressed API rows in `docs/API.md` into exact method/path rows.
- Add a route-vs-doc test that fails when a new `/api/...` route is undocumented.
- Keep aliases/query examples as notes under exact rows, not as compressed route
  cells.

### 5. Compare N Models Side By Side

Goal: give users a direct model comparison surface outside Council's judged
answer flow.

Scope:

- Create a comparison workspace where the same prompt runs against selected
  models in parallel.
- Show answers, latency, usage, provider route, grounding sources, and export.
- Reuse the current provider filters/model picker and chat streaming contracts.

### 6. RAG Phase 2

Goal: improve Knowledge retrieval quality and citation reliability.

Scope:

- Add hybrid lexical/vector retrieval and reranking.
- Evaluate `sqlite-vec` for local KNN once data size justifies it.
- Strengthen citation grounding so answers cite the exact chunk/title more
  consistently.

### 7. Advanced Chat Tools Contracts

Goal: expand the composer Tools popover only when backend contracts exist.

Scope:

- Web Fetch toggle for explicit URL retrieval.
- Fusion/compare/advisor/subagent controls once their backend behavior is
  defined.
- Optional response-profile controls if they should become per-chat instead of
  app-wide settings.

### 8. Faster Local Inference

Goal: reduce local model latency where the runtime supports it.

Status: parked. True speculative decoding remains blocked until Ollama supports
the needed GGUF path in our target setup; keep current warm/keep-alive controls
as the practical performance path.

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
ready. If the report is not ready, the next independent implementation phase is
**API Docs Mechanical Verification**, followed by **Compare N Models Side By
Side**.
