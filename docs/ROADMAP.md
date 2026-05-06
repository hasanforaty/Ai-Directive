<!-- AI-DOC
covers: docs/ROADMAP.md, README.md roadmap section, cross-session planning
directive: Keep this roadmap current when priorities, phase boundaries, or
           cross-AI ownership rules change. Update README's public roadmap when
           user-visible milestones move.
last-verified: 2026-06-29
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
- Chat queued steering now supports multiple queued messages while a response
  streams; queued items are editable/cancellable and send FIFO.
- MCP `npx` catalog servers use an app-owned npm cache, so a broken user
  `~/.npm` cache does not block one-click MCP setup.
- Direct GGUF URL downloads are SSRF-guarded, redirect-checked, timeout-bounded,
  and capped by `MODEL_DOWNLOAD_MAX_BYTES`.
- Agent data-file attachments are validated before an agent session is created;
  workspace setup failures now mark the session `error` instead of leaving it
  `running`.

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

### 1. Workflow Mutating Tool Gate

Goal: make workflow tool execution match the app's mutation safety model.

Scope:

- Reject or require explicit trust for workflow `tool` steps whose registry entry
  has `mutates=True` (`write_file`, `run_command`, MCP tools).
- Prevent scheduled runs from executing untrusted mutating workflows.
- Show the trust state and warnings in Workflows UI.
- Add backend tests for trusted/untrusted manual and scheduled runs.

### 2. Web Grounding Failure Semantics

Goal: if a user asks for web-grounded chat and retrieval fails, the app must not
quietly produce an ungrounded normal answer.

Scope:

- When `use_web:true` has no usable result block, fail the turn before model
  generation or inject an explicit retrieval-failed instruction.
- Keep the visible source/error chip.
- Add regression tests for missing SearXNG and upstream search failure.

### 3. Mobile UI Polish For High-Frequency Controls

Goal: remove remaining narrow-viewport clipping in the composer and Models memory
summary.

Scope:

- Split or wrap Chat/Council/Group composer controls on mobile.
- Keep attach/tools/export/send reachable without horizontal overflow.
- Reflow `MemoryPanel` summary so text/progress/chevron fit at ~390px width.
- Verify with Playwright screenshots or layout measurements.

### 4. Cloud Model Activation Validation

Goal: enforce the model activation API contract server-side.

Scope:

- `PUT /api/models/cloud` should reject unknown/non-cloud model ids.
- Validate against `list_cloud_catalog()` before writing settings.
- Add tests for unknown ids and normal activation/deactivation.

### 5. Workflow Planner Schema Placement

Goal: make AI-planned workflow `output_schema` fields land where the engine
actually enforces them.

Scope:

- Add top-level `output_schema` to planner output schema.
- Normalize misplaced `config.output_schema` for compatibility.
- Add planner regression tests.

### 6. Run Cancellation Hardening

Goal: cancellation should stop underlying process/container work, not just the
async wrapper.

Scope:

- Track subprocess/container handles for workflow code steps and agent
  `run_command`.
- Kill the running process/container on cancel.
- Add tests with long-running commands.

### 7. Architecture And README Refresh

Goal: make top-level docs match the current app after the hardening pass.

Scope:

- Refresh `docs/ARCHITECTURE.md` module map and data path references.
- Update README's public feature/roadmap view for provider profiles, remote
  nodes, MCP, RAG, diagnostics, and hardening status.

### 8. Compare N Models Side By Side

Goal: give users a direct model comparison surface outside Council's judged
answer flow.

Scope:

- Create a comparison workspace where the same prompt runs against selected
  models in parallel.
- Show answers, latency, usage, provider route, grounding sources, and export.
- Reuse the current provider filters/model picker and chat streaming contracts.

### 9. RAG Phase 2

Goal: improve Knowledge retrieval quality and citation reliability.

Scope:

- Add hybrid lexical/vector retrieval and reranking.
- Evaluate `sqlite-vec` for local KNN once data size justifies it.
- Strengthen citation grounding so answers cite the exact chunk/title more
  consistently.

### 10. Advanced Chat Tools Contracts

Goal: expand the composer Tools popover only when backend contracts exist.

Scope:

- Web Fetch toggle for explicit URL retrieval.
- Fusion/compare/advisor/subagent controls once their backend behavior is
  defined.
- Optional response-profile controls if they should become per-chat instead of
  app-wide settings.

### 11. Faster Local Inference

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

The next recommended implementation phase is **Workflow Mutating Tool Gate**,
followed by **Web Grounding Failure Semantics**. Both are independent backend
safety fixes and should use separate worktrees.
