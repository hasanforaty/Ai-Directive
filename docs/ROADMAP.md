<!-- AI-DOC
covers: docs/ROADMAP.md, README.md roadmap section, cross-session planning
directive: Keep this roadmap current when priorities, phase boundaries, or
           cross-AI ownership rules change. Update README's public roadmap when
           user-visible milestones move.
last-verified: 2026-07-09
-->

# Roadmap And Work Order

This is the active coordination plan for the next phases. It is intentionally
more operational than `docs/STATUS.md`, which is historical background.

## Voice (text-to-speech) — active track

A new modality (audio out), separate from chat. **Phases 0–1** are implemented on
branch `voice/comfyui-tts`: read-aloud with preset voices, the ComfyUI backend,
the swappable `/api/tts` seam, the forward-compatible `voice`+`seed` contract, and
the **voice bank** (`tts_voices` → addressable `preset:`/`designed:` ids + voice
design). Next is **Phase 2** (voice cloning, consent-gated). Full phasing, the
ComfyUI sidecar setup, and the safety stance (cloned voices are first-party only
and never exported over the API) live in [docs/backend/tts.md](backend/tts.md).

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
  encrypted key plumbing, paid/default-off activation, and AgentRouter/NVIDIA
  supplied as `provider-profiles/*.json` instead of built-in code.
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
- Workflow mutating-tool trust gate: manual runs require
  `allow_mutating_tools=true` for `mutates:true` tools, scheduled runs only
  execute reviewed steps marked `trust_mutation:true`, and nested map sub-steps
  are guarded by the same engine check.
- Web grounding failure semantics: `use_web:true` chat turns emit visible
  source/error chips and stop before model generation when web search fails or
  returns no usable web source.
- Mobile UI polish for high-frequency controls: Chat/Council/Group composer
  controls reflow into a no-overflow mobile layout, and the Models memory
  summary/warm controls wrap cleanly at narrow widths.
- Cloud model activation validation: `PUT /api/models/cloud` rejects unknown or
  non-cloud ids before persisting enabled/disabled settings.
- Workflow planner schema placement: generated workflow steps now support
  top-level `input_schema` and `output_schema`, normalize misplaced schema
  fields out of `config`, preserve schemas through save/load and UI review, and
  prompt the planner to prefer typed step contracts where knowable.
- Run cancellation hardening: workflow code steps and shared `run_command`
  sandbox calls now use cancellable subprocess/container execution so cancel
  stops the underlying child process or Docker container best-effort.
- Architecture and README refresh: top-level docs now describe implemented
  remote nodes, provider profiles, MCP, RAG/grounding, diagnostics, usage
  telemetry, and hardening status.
- RAG tagged Knowledge scopes: Knowledge documents can be tagged during
  paste/upload/URL ingestion, retagged later, searched by tag, and selected tag
  scopes flow through Chat, Council, Group, and the agent `rag_search` tool.
- Compare N models side by side: the Compare workspace runs one stateless stream
  per selected model in parallel, shows route/source/usage details, supports
  Knowledge/Web grounding with tag scopes, and exports Markdown reports.
- Advanced chat Tools contract, Web Fetch: Chat/Council/Group and Compare can
  pass exact public URLs through `fetch_urls`; the backend fetches them with the
  existing SSRF-safe web fetcher and returns normal source chips.
- RAG quality pass, hybrid retrieval: `rag.retrieve()` now combines embedding
  cosine similarity with a lightweight lexical scorer over title/source/text, so
  exact project terms, IDs, and filenames can outrank semantically similar but
  textually irrelevant chunks.
- Stabilization report fixes from `DEBUG_ORCHESTRATOR_REPORT.md` and
  `STABILIZATION_REAL_USECASE_REPORT.md`: SearXNG health no longer emits empty
  timeout diagnostics, read-only project agents can use project-relative paths
  safely, agent loop/delegate failures surface partial answers and errors,
  common read-only MCP tools avoid mutation gates, and Knowledge empty actions
  are disabled.
- Second Mind Memory MVP through Phase 6: file-backed Markdown notes,
  schema-v3 SQLite index/proposal/audit tables, memory CRUD/search/recall APIs,
  explicit Chat/Council/Group/Agent/CLI recall, a Memory inspector page,
  reviewed proposal apply/reject flow, spotlighted untrusted recall blocks, and
  regression tests for delete, redaction, tool registration, and injection
  hardening.
- Microsoft MarkItDown is available as a reviewed, trust-gated MCP catalog
  entry. It installs disabled, starts through `uvx markitdown-mcp` only after
  the user enables it, and exposes `convert_to_markdown` as a read-only MCP tool
  for agents/workflows. It is not yet wired into automatic Knowledge ingestion.

The untracked report files currently expected in the main checkout are
`DEBUG_ORCHESTRATOR_REPORT.md` and `STABILIZATION_REAL_USECASE_REPORT.md`,
produced outside this lane. Do not stage them unless the user explicitly asks.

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

## Current Remaining Expansion Plan

The known logical gaps are closed as of the current audit; the remaining work is
product expansion and quality hardening. Implement each independent phase in its
own worktree and merge only after focused tests pass.

Recommended order:

1. **MarkItDown URL ingestion** — implemented. The optional MarkItDown Knowledge
   converter now applies to URL ingestion as well as uploaded files, while
   preserving the existing SSRF-safe web fetch preflight and built-in fallback.
2. **Memory proposal extraction P2** — implemented. The Memory page and API now
   support explicit reviewed proposals plus opt-in model-assisted
   ADD/UPDATE/DELETE/NOOP extraction from completed text, with redaction, no
   automatic writes, and tests for secret-like data.
3. **Memory eval/safety fixtures** — implemented. The eval harness includes a
   `memory_safety` dataset and `memory-safety` preset for memory-on/off,
   project-isolation, and stored-context attack smoke checks.
4. **MCP/tool trace drill-in** — first drill-in slice implemented. Agentic chat
   already persists per-message `tool_calls`, and Dev recent MCP audit cards now
   expand to show full redacted input/output/error summaries. Remaining
   follow-up: attach per-run MCP audit rows directly to Agent/Workflow detail
   records when the backend stores run ownership for MCP calls.
5. **MCP/security hardening P2** — first UI warning slice implemented. Settings
   MCP rows now show read-only/mutating tool counts, expanded per-tool safety
   labels, and stronger enable confirmation when mutating tools are registered.
   Audit regression coverage now includes startup failures, protocol-level tool
   errors, exception redaction, and truncation. Markdown rendering review found
   remote images are inert labels and links use `rel=noreferrer`. Remaining
   follow-up: deeper package provenance verification.
6. **RAG quality P2** — eval/source-confidence slice implemented. The eval
   harness now has a `rag-quality` preset and Knowledge search cards expose
   source/citation labels plus vector/lexical/rerank signal chips. Remaining
   follow-up: optional model-assisted reranking for ambiguous corpora.
7. **Advanced chat Tools contracts** — read-only contract slice implemented.
   Chat Tools now has an Agentic tools drill-in with max tool steps, the API
   accepts only `tool_mode:"read_only"` and rejects planned modes, and
   Fusion/Advisor/Subagent are visible as disabled planned contracts. Remaining:
   implement those backend behaviors before enabling their controls.
8. **Desktop/no-Docker launcher polish** — macOS launcher/search-url slice
   implemented. The documented `AI Directive.command` remains executable and
   forwards launcher flags, `scripts/launch.py --search-url` can use an existing
   SearXNG without manual env setup, and `--with-search` waits briefly for
   bundled SearXNG readiness. Remaining follow-up: signed/package-style desktop
   distribution.
9. **Gateway real-client compatibility** — respond to concrete Cursor/OpenAI
   SDK/Anthropic SDK incompatibilities found during real use; avoid broad API
   cloning without a failing client case.
10. **Faster local inference** — keep parked until Ollama exposes a practical
    speculative decoding or equivalent path for the target setup.

## Recommended Order

### 1. Second Mind Memory Design

Goal: define durable, inspectable memory before implementation starts.

Status: done.

Scope:

- Use [SECOND_MIND.md](SECOND_MIND.md) as the implementation contract.
- Split memory into app/user memory and project memory.
- Store project memory in visible project-local files such as
  `.aidir/memory/*.md`; keep SQLite/vector indexes as derived caches.
- Define how Chat, Council, Group, Compare, Agent, Workflows, and CLI may recall
  memory.
- Treat recalled memory as untrusted context, never as instructions.
- Define user controls for search, add, edit, pin, forget, disable, export, and
  per-project opt-in.

### 2. Second Mind Memory P1: Backend MVP

Goal: create the storage and API foundation without silent prompt injection.

Status: first MVP done. Remaining follow-up: stronger project auto-detection for
CLI project memory and embeddings/vector indexing.

Scope:

- Add file-backed app/project memory stores plus derived SQLite metadata.
- Add create/list/search/update/delete endpoints.
- Add lightweight retrieval over memory title/body/tags/source/project.
- Add tests for storage, project isolation, tag filtering, and deletion.
- Do not automatically inject memory into model prompts in this phase.

### 3. Second Mind Memory P2: Recall Integration

Goal: make memory useful in real runs while keeping it visible and controllable.

Status: implemented for Chat, Council, Group, Compare, Agent, and CLI;
`/api/complete` supports the same fields.

Scope:

- Add memory recall to Chat, Council, Group, Compare, Agent, and CLI paths.
- Show recalled memories as chips/source blocks, similar to Knowledge.
- Add per-run memory toggles and tag/project scopes.
- Ensure CLI detects project memory from the current working directory.
- Keep memory disabled for a run when the user explicitly turns it off.

### 4. Second Mind Memory P3: Inspector UI And CLI Commands

Goal: let users understand and manage what the app remembers.

Status: first Memory page and CLI/REPL commands done, including edit-in-place,
pin controls, visible export, and project-memory indicators. Remaining
follow-up: backlinks/usages and graph-style navigation.

Scope:

- Add a Memory inspector page/panel with search, tags, backlinks/usages, edit,
  pin, forget, and export.
- Add CLI commands: `/memory`, `/memory search <query>`, `/memory add`,
  `/memory off`, `/memory project on`, and `/memory forget <id>`.
- Add clear indicators such as `Memory: project + app` or `Memory: off`.

### 5. Second Mind Memory P4: Reviewed Auto-Extraction

Goal: help users create memory without making hidden irreversible changes.

Status: implemented for explicit and opt-in assisted review. Explicit
`remember:`/`memory:` lines create add proposals with secret-like redaction.
Assisted extraction requires a selected model and proposes reviewed
ADD/UPDATE/DELETE/NOOP changes from completed text; noop creates no queue row,
and notes are unchanged until the user applies a proposal. Remaining follow-up:
automatic post-turn/run proposal triggers, if they can be made cost-visible and
non-surprising.

Scope:

- Use structured extraction to propose ADD/UPDATE/DELETE/NOOP memory changes
  from completed conversations or agent runs.
- Require review/undo for automatic memory changes.
- De-duplicate and consolidate related memories.
- Never store secrets, one-off task text, or transient provider errors by
  default.

### 6. Second Mind Memory P5: Eval And Safety Hardening

Goal: prove memory improves useful recall without corrupting unrelated tasks.

Status: first regression coverage done. The eval harness includes memory-on/off,
project-isolation, and stored-context attack fixtures via the `memory_safety`
dataset and `memory-safety` preset. Backlink/mention inspection plus per-note
recall usage APIs are implemented. Remaining follow-up: broader stored-context
attack benches and graph UI.

Scope:

- Add memory-on/off eval fixtures for app and project memory.
- Add prompt-injection tests where retrieved memory tries to override user or
  system instructions.
- Add audit logs for recalled memory ids without storing prompt bodies.
- Add regression tests for forgetting and project isolation.

### 7. Anthropic-Compatible Local Endpoint

Goal: let external Anthropic `/v1/messages` clients use AI Directive local models.

Status: first text-only adapter implemented. It is token-protected, local-Ollama
by default, supports non-streaming and Anthropic-style SSE streaming, and can be
widened to cloud routes only with explicit env opt-in.

Scope:

- Add an opt-in, localhost/token-protected `/v1/messages` adapter.
- Start with plain text and streaming.
- Default to local Ollama models only; require explicit opt-in before exposing
  cloud-keyed or remote-node routes so the app cannot become a paid-key relay.

### 8. Prompt Budget And Context Compacting

Goal: every model call should fit deterministically inside the selected model's
context window and avoid accidental high-cost paid calls.

Status: implemented as the first shared budgeter and manual compaction surface.
The app already had basic chat-history compaction through `context.build()`:
recent turns are kept and older turns can be folded into a rolling summary. It
now also performs a final budget pass after Knowledge/RAG chunks, Second Mind
memories, web search/fetch blocks, attachments, and CLI project files are
combined; chat streams emit a `context_budget` status report, the Tools popover
can arm compacting for the next turn, and the CLI has `/context`, `/compact`,
`--compact-now`, and `--compact-model`.

Scope:

- Add a shared prompt budgeter that receives model id, base messages, current
  user turn, Knowledge hits, memory notes, web/search/fetch blocks, attachments,
  and tool context, then returns a fitted prompt plus a budget report.
- Define source priority for trimming/compacting: system/developer constraints,
  current user request, explicitly selected files/attachments, exact fetched
  URLs, selected Knowledge tags, selected memories, recent conversation turns,
  then older summaries.
- Add a final global token-budget pass after grounding and memory are appended,
  so a small local model does not receive an over-window prompt.
- Return a clear error when the current user turn or explicitly selected files
  alone exceed the model window and cannot be compacted safely.
- Add paid-route guards: preflight token estimate, optional estimated cost when
  pricing metadata is known, and confirmation thresholds before very large paid
  calls.
- Add a configurable summarizer model so paid models are not automatically used
  for background compaction unless the user chooses that.
- Expose compaction controls in the chat Tools popover: compacting model
  (`auto`, local/free preferred, or explicit model override), manual "Compact
  now", and a visible report showing which context categories were summarized,
  trimmed, or kept.
- Add matching global Settings defaults for compaction model and paid-compaction
  policy, with per-chat Tools overrides.
- Make CLI preflight project-aware: show model window, estimated input tokens,
  history mode, included Knowledge/Memory/files, paid/free route status, and
  whether context was compacted.
- Add CLI controls for compaction: `--compact-model <model_id>`, `--compact-now`,
  a REPL `/compact` command, `/context` budget status, and default
  no-paid-compaction behavior unless explicitly allowed.
- Add CLI task modes for programming use (`ask`, `edit`, `audit`, `agent`,
  `plan`) so the CLI reads relevant files and project memory instead of dumping
  an entire repository into the prompt.
- Add regression tests for huge history, huge docs/web/memory, too-large current
  turns, paid threshold confirmation, and CLI budget reporting.

### 9. RAG Quality Follow-Up

Goal: improve citation precision beyond the first hybrid retrieval pass.

Status: implemented as a dependency-free quality pass: Knowledge retrieval now
adds source/citation labels, exposes chunk ids and rerank scores, and applies a
diversity reranker so one long document does not crowd out other relevant
sources.

Scope:

- Optional LLM/cross-encoder-style reranking for ambiguous Knowledge corpora.
- Stronger inline citation rendering, hovercards, and source-title polish.

### 10. Security / MCP Hardening Follow-Up

Goal: continue hardening host-executed and stored-context surfaces.

Status: MCP scan follow-up implemented. Configured MCP servers now have a safe
`GET /api/mcp/scan` report, Dev status marks scan failures before startup, and
validation catches control-character args plus oversized/NUL env values.

Scope:

- mcp-scan or equivalent MCP config/tool scan before enabling high-risk servers.
- Markdown/image/link exfiltration CSP review.
- Additional prompt-injection and stored-memory safety benches.
- Symlink/TOCTOU hardening review for file tools if new memory paths expose it.

### 11. Advanced Chat Tools Contracts: Remaining Designs

Goal: expand the composer Tools popover only when backend contracts exist.

Status: read-only contract slice implemented. The Tools popover has an Agentic
tools drill-in, exposes max tool steps for the supported read-only loop, and
shows Fusion/Advisor/Subagent as disabled planned contracts. `/api/chat`
accepts only `tool_mode:"read_only"` and rejects unsupported planned modes.

Scope:

- Fusion/advisor/subagent controls once their backend behavior is defined.
- Optional response-profile controls if they should become per-chat instead of
  app-wide settings.

### 12. No-Docker / Desktop Launcher Follow-Up

Goal: finish the first-run experience so users do not manually assemble local
services.

Status: macOS launcher/search-url slice implemented. `AI Directive.command`
supports double-click startup and forwards CLI flags, `scripts/launch.py
--search-url <url>` sets `AIDIR_SEARXNG_URL` for an existing SearXNG instance,
and `--with-search` waits briefly for the bundled SearXNG service before
starting the backend.

Scope:

- Keep SearXNG/Ollama/service health clear in Dev.
- Keep first-run launch paths simple for non-developer installs.
- Continue reducing required manual configuration.

### 13. Faster Local Inference

Goal: reduce local model latency where the runtime supports it.

Status: parked. True speculative decoding remains blocked until Ollama supports
the needed GGUF path in our target setup; keep current warm/keep-alive controls
as the practical performance path.

### 14. Research-Backed Orchestration Patterns

Goal: turn the latest community-pattern research into small, testable
AI Directive surfaces without overstating quality claims.

Status: P1 backend/tool set implemented, Chat/CLI Integration P2 implemented,
Eval Gate P2 implemented, Co-STORM P2 implemented, and MoA/Self-MoA P2
implemented. See
[ORCHESTRATION_RESEARCH_PLAN.md](ORCHESTRATION_RESEARCH_PLAN.md) for the durable
phase contract.

Scope:

- Add Solo Performance Prompting as a low-cost single-model "inner council"
  pattern/tool.
- Add Self-Refine as a bounded draft → critique → revise pattern/tool.
- Add Multi-Agent Debate as a council-derived critique-round pattern/tool.
- Add Chain-of-Agents as a long-input tool that carries compact state across
  chunks instead of overflowing context.
- Add Co-STORM as a research scaffold tool first, then a dedicated cited
  research workspace later.
- Follow with UI/CLI controls, eval gates, Co-STORM research workspace, and a
  first MoA/Self-MoA backend surface before promoting any orchestration quality
  claims. The eval harness now has a `research-modes` preset and
  `--include-research-modes` flag to compare single, solo, self-refine, council,
  and debate with per-arm call-cost reporting. The Research page now exposes a
  Co-STORM scaffold workspace through `/api/research/co-storm`, with source
  notes, perspective count, and Markdown export. The first Self-MoA backend
  slice adds a `self_moa` pattern plus `self_moa_prompt` tool: one model creates
  several candidate answers and aggregates a final response.

### 15. Context Compacting Tools UX Follow-Up

Goal: make compaction controls feel like the rest of the chat Tools popover.

Status: implemented. Chat memory and Context compacting now live behind
drill-in rows in the chat Tools popover, and compacting model selection uses the
shared searchable model picker with a clear-to-auto action.

Scope:

- Replace the raw compacting-model text input with the existing model picker.
- Move Chat memory mode/turns and Context compacting controls behind drill-in
  rows (`>`) like Web Fetch, instead of showing every setting at the top level.
- Keep the one-click "compact next turn" affordance visible in the drill-in view.

### 16. Connection Control / API Gateway Routes

Goal: let the user give an external application one AI Directive token and map
that token to an internal route such as Chat, Council, Group, Workflow, or later
Agent, without exposing which provider/model/orchestration is actually used.
The external app calls a familiar provider-compatible API; AI Directive returns
only the final response.

Status: Phases 1-8 are implemented: token contract, OpenAI-compatible gateway,
RAG-aware route config, Chat/Council/Group/Workflow route execution, Settings
management UI/test harness, streaming, Anthropic gateway-token routing, and
basic limits/security hardening, plus CLI/docs adoption polish. Further work
should be driven by real client compatibility reports rather than broad ad hoc
expansion because this surface touches auth, routing, RAG, workflow execution,
logs, usage/cost controls, and provider-compatible API semantics.

Core product contract:

- External clients receive an AI Directive token and call an OpenAI-compatible
  or Anthropic-compatible endpoint.
- The token maps to one or more user-named exposed model aliases such as
  `aidir-coder` or `project-docs-council`.
- The client does not choose arbitrary internal models by default. It requests
  an alias; AI Directive resolves that alias to a configured route.
- The route can enable Knowledge/RAG, Memory, Web/Web Fetch, and tool-calling
  with explicit per-connection permissions.
- The response must be shaped like the external API the client called while the
  internal run may be Chat, Council, Group, Workflow, or Agent.
- Store token hashes only; show plaintext tokens only at generation/rotation.

Recommended phases:

#### Phase 1. Gateway Data Model And Token Contract

Goal: add the persistent connection/alias model without yet exposing broad
external execution.

Status: implemented. `backend/app/gateway.py` now generates `aidir_...` tokens,
stores only PBKDF2-SHA256 token hashes, validates aliases/API styles/route
types, authenticates enabled connections, rotates tokens, and records redacted
gateway events. SQLite has `api_connections` and `api_connection_events`; normal
DB list/get helpers never return token hashes.

Scope:

- Add `api_connections` with name, enabled flag, token hash, API style
  (`openai`, `anthropic`, or `both`), exposed aliases, route type, route config
  JSON, limits JSON, created/updated timestamps, and rotation metadata.
- Add `api_connection_events` for request audit rows: connection id, alias,
  route type, status, latency, usage summary, error class/message, and created
  timestamp. Do not store prompt bodies or tokens in events.
- Add token generation, one-time plaintext display, hash verification,
  enable/disable, revoke, and rotate helpers.
- Decide the first supported alias shape: start with one alias per connection
  unless the UI cost of multiple aliases is clearly worth it.
- Tests: token hash verification, rotation/revocation, disabled connection
  rejection, event redaction.

#### Phase 2. OpenAI-Compatible Chat Gateway MVP

Goal: make the common external-app path work first.

Status: implemented. `GET /v1/models` authenticates Connection Control gateway
tokens and returns only the token's exposed alias. `POST /v1/chat/completions`
accepts non-streaming OpenAI-compatible chat requests for `chat` routes, maps
the alias to `route_config.model_id`, runs the existing `single_chat` pattern,
returns OpenAI-style choices/usage, rejects unsupported streaming/unknown
fields/non-chat routes explicitly, and records redacted usage/latency/error
gateway events without prompt bodies.

Scope:

- Add authenticated `GET /v1/models` for gateway tokens. It returns only the
  aliases that token is allowed to use.
- Add non-streaming `POST /v1/chat/completions` for a Chat route.
- Convert OpenAI messages into AI Directive messages, run the mapped single-chat
  route, and convert the final answer back into OpenAI-compatible JSON.
- Ignore or reject unsupported OpenAI fields explicitly instead of silently
  pretending to support them.
- Record usage/latency/event rows.
- Tests: auth, alias mismatch, disabled connection, non-stream response shape,
  route errors converted to provider-compatible errors.

#### Phase 3. RAG-Aware Route Configuration

Goal: make Knowledge/RAG a first-class connection feature, because this is one
of the main reasons to hide AI Directive behind a provider-compatible token.

Status: implemented for OpenAI-compatible chat routes. `route_config` can enable
`use_docs`, `doc_tags`, fixed `fetch_urls`, `use_memory`, `memory_scope`,
`memory_project_path`, `memory_tags`, `use_web`, and `memory_mode` /
`memory_turns`. The gateway uses the existing `grounding`, `memory`, and
`prompt_budget` paths, stops with an audited provider-style error when requested
web/fetch grounding fails, and stores only bounded source summaries in gateway
events.

Scope:

- Route config supports `use_docs`, `doc_tags`, `fetch_urls` policy,
  `use_memory`, `memory_scope`, `memory_project_path`, `memory_tags`,
  `use_web`, and `memory_mode`/`memory_turns`.
- For external apps, prefer tag-scoped Knowledge routes such as
  "this token answers only from `project-a` and `api-docs`."
- Use existing `grounding.gather(...)`, `rag.retrieve(...)`, source chips, and
  prompt-budget paths rather than creating a separate RAG stack.
- Persist source metadata in gateway events only as bounded summaries or ids;
  avoid storing full retrieved chunks in audit logs.
- Tests: tag-scoped retrieval, no-doc fallback/error behavior, exact-field
  citation behavior, prompt-budget fit with retrieved context.

#### Phase 4. Council / Group / Workflow Route Types

Goal: let one external token hide higher-level AI Directive orchestration.

Status: implemented for OpenAI-compatible non-streaming chat completions.
`main.py` now has a shared gateway route runner for `chat`, `council`, `group`,
and `workflow`. Council returns the judge response. Group returns joined
participant replies by default, or one configured participant with
`response_mode:"participant"` and `final_participant`. Workflow routes execute a
reviewed saved workflow synchronously, map the latest prompt to `input_key`
(default `prompt`), optionally include messages/default input fields, and return
the selected `output_path`/`output_field`.

Scope:

- Add a shared backend runner:
  `run_connection_route(connection, provider_request) -> GatewayResult`.
- Support route type `council`: configured members, judge, grounding flags, and
  final judge response returned to the caller.
- Support route type `group`: configured participants; define clearly whether
  the returned final response is concatenated participant replies, a selected
  participant, or a configured judge/aggregator follow-up.
- Support route type `workflow`: run a selected workflow with mapped input and
  return the configured final output field.
- Keep mutating workflow/tool routes disabled unless the connection explicitly
  allows them and the workflow step has its existing trust marker.
- Tests: each route type returns one final response, errors are durable/audited,
  usage is rolled up, and RAG settings flow through route execution.

#### Phase 5. Settings UI And Local Test Harness

Goal: make the feature usable and inspectable without asking users to edit JSON.

Status: implemented. `/api/gateway/*` exposes safe management endpoints for
listing, creating, updating, deleting, rotating, testing, and inspecting
redacted events. Settings has an API Gateway section for JSON route config,
limits, one-time token copy, enable/disable, token rotation, deletion, OpenAI
curl snippets, local test prompts, and recent call logs.

Scope:

- Settings section: "Connections" / "API Gateway Routes".
- Create/edit connection: name, enabled, API style, alias, route type, model or
  members/judge/workflow, RAG/Memory/Web toggles, tag selectors, limits, and
  paid-model permission.
- Generate/rotate/revoke token with one-time copy UX.
- Show OpenAI and Anthropic client snippets with base URL, alias, and token
  placeholder.
- Add a "Test route" button that sends a prompt through the selected route and
  shows final response, usage, sources, and event row.
- Add recent call logs with status/latency/usage and no prompt-body leakage.

#### Phase 6. Anthropic-Compatible Gateway And Streaming

Goal: broaden compatibility after the non-stream OpenAI path is stable.

Status: implemented. OpenAI-compatible `stream:true` emits final-text-compatible
SSE chunks plus `[DONE]` for gateway routes. `/v1/messages` checks Connection
Control tokens first, so `anthropic`/`both` gateway routes can return
Anthropic-style JSON or SSE; the legacy static local-Ollama token path remains
as fallback.

Scope:

- Extend the existing Anthropic-compatible `/v1/messages` work so gateway
  tokens can route through Connection Control instead of only the current static
  local-compatible behavior.
- Add streaming for OpenAI-compatible chat completions and Anthropic messages
  where the mapped route supports meaningful streaming.
- For Council/Workflow routes, decide whether to stream internal intermediate
  events or only stream final text; default to final-text-compatible streaming
  unless the client opts into AI Directive-specific event metadata.
- Tests: Anthropic auth/shape, streaming frame shape, disconnect behavior, and
  durable event audit.

#### Phase 7. Limits, Cost Controls, And Security Hardening

Goal: make it safe to hand tokens to other local apps and services.

Status: implemented for the first enforceable guard set. Shared gateway route
execution now enforces `max_request_bytes`, `max_prompt_tokens`,
`max_runtime_seconds`, `max_calls_per_window` + `window_seconds`, and
`allow_paid:false` paid-model blocking for explicitly configured model ids.
Dev status includes an API gateway service row with enabled/configured route
counts and recent failure counts.

Scope:

- Per-connection max request body size, max prompt tokens, max runtime, max
  calls per window, and optional daily usage/cost budgets.
- Paid model use is disabled by default and must be explicitly enabled per
  connection.
- Tool calling, mutating tools, Web, Memory, and broad Knowledge access are all
  opt-in per connection.
- Add clear errors for limit exceeded, disabled paid route, disabled tool, and
  missing RAG/embed/search services.
- Add Dev/Settings health checks for gateway auth, active connections, recent
  failures, and route smoke tests.
- Security review: token leakage, prompt/log retention, SSRF in URL fetch
  policies, workflow mutation gates, and provider-compatible error leakage.

#### Phase 8. CLI And Documentation Polish

Goal: make Connection Control easy to adopt from scripts and external tools.

Status: implemented. The CLI now has `aidir gateway list/create/test/events/
snippet/rotate/delete` commands, README documents OpenAI/Anthropic client setup,
API docs state supported fields and smoke checks, and architecture docs show the
external-app -> token -> internal route -> provider-compatible response flow.

Scope:

- CLI commands to list/create/test/revoke connections, or at least print the
  current gateway aliases and example client config.
- README section with example OpenAI-compatible and Anthropic-compatible client
  setup.
- API docs with supported/unsupported fields and route behavior.
- Architecture docs showing external app -> gateway token -> internal route ->
  provider/orchestration -> final provider-compatible response.
- Real-usecase test checklist for Cursor-like clients, simple Python OpenAI SDK,
  curl, and Anthropic SDK where supported.

#### Phase 9. Public Embed Chat For Route-Bound Customer Assistants

Goal: let an AI Directive user publish a browser-safe chat widget backed by one
configured Connection Control route, without exposing the private gateway token
or internal model/provider choices.

Status: MVP implemented. Public `embed_...` keys bind to a single gateway route,
safe Settings rows never expose key hashes, allowed origins are enforced, the
backend serves `widget.js` plus an isolated iframe chat, and Settings can create,
enable/disable, rotate, delete, and copy snippets. The hotel customer-service RAG
fixture under `docs/fixtures/rag_hotel/` is the first manual quality test set.

Scope:

- Implemented: public embed records tied to existing gateway route ids, enabled
  state, allowed origins, title/welcome config, widget request/message limits,
  browser-facing chat endpoint, widget loader, iframe UI, and Settings snippet
  management.
- Implemented hardening: per-session/IP `max_calls_per_minute` limits, basic
  theme controls (position, short button label, hex accent color), and optional
  bounded transcript retention with row/storage pruning plus Settings list/clear.
- Remaining hardening: streaming widget responses and hosted test harness pages
  for the `hotel-demo` fixture.
- Manual quality test: create a route Knowledge-scoped to
  `doc_tags=["hotel-demo"]`, bind an embed chat, ask the eval prompts, confirm
  source chips and unknown-question behavior.

## Parallel Work Rules For Upcoming Phases

- Use a new worktree for every independent phase or fix.
- A full-stack feature owns its API contract (`frontend/src/api.ts` and
  `frontend/src/types.ts`) in the same branch as the backend endpoint.
- Pure UI polish can run in parallel only when it consumes existing endpoints.
- Do not let two sessions edit the same route, table, or shared type at once.
- Merge only after relevant tests/builds pass; leave unrelated untracked files
  untouched.

## Recommended Immediate Start

Second Mind Phase 0-6, the Anthropic-compatible endpoint, Prompt Budget,
RAG Quality Follow-Up, Security/MCP hardening, orchestration P1 tools, Chat/CLI
Integration P2, Eval Gate P2, Co-STORM P2, MoA/Self-MoA P2, and Context
Compacting Tools UX are complete. The next agreed sequence is a six-phase
agentic tooling/Knowledge hardening plan. Phase 3 is explicitly an opt-in
**Chat Tools -> Tool calling** toggle, not a separate top-level page.

## Next Six-Phase Plan: Agentic Tooling And Knowledge

### Phase 1. MCP / Tool Trace Visibility

Goal: make every tool call visible enough that users can trust agentic behavior
before normal chat gains tool-calling.

Status: first Dev visibility slice implemented. `/api/dev/status` includes the
latest MCP audit rows and Dev shows redacted input/output/error summaries with
server/tool/status and mutating/read-only labels; rows can be expanded for full
redacted details. Agentic Chat already persists and reloads compact per-message
tool-call cards. Follow-up remains to attach MCP audit rows directly to
Agent/Workflow runs once MCP call ownership is stored.

Scope:

- Surface recent MCP audit rows and per-run tool-call summaries in a user-facing
  place, starting with Agent/Workflow/Dev where tool execution already exists.
- Show tool name, server/source, mutating/read-only badge, status, duration when
  available, bounded/redacted input summary, bounded/redacted output/error
  summary, and link back to the owning run when available.
- Keep secret redaction and truncation in backend summaries; never expose raw
  provider keys, bearer tokens, prompt bodies, or full large outputs.
- Add regression coverage for redaction, truncation, and visible read-only vs
  mutating labels.

### Phase 2. MarkItDown -> Knowledge Integration

Goal: make Microsoft MarkItDown useful for document ingestion without making it
mandatory or silently starting host code.

Status: implemented for uploaded files and URL ingestion. Knowledge uploads can
prefer the enabled MarkItDown MCP converter and fall back to built-in extraction
with response provenance/warnings. URL ingestion always runs the existing
SSRF-safe `web.fetch` preflight before optional MarkItDown conversion and falls
back to the built-in fetched text with a warning when MarkItDown is unavailable
or fails.

Scope:

- Add an optional Knowledge conversion path that can call
  `mcp__markitdown__convert_to_markdown` when the MarkItDown MCP server is
  installed, enabled, healthy, and selected by the user/settings.
- Use MarkItDown output as Markdown text for supported uploads/URLs, then feed
  the existing chunk/embed/tag pipeline.
- Preserve the current built-in PDF/DOCX/XLSX/text extractors as fallback.
- Show ingestion provenance such as `converted_by: markitdown` or
  `converted_by: built-in`.
- Add mocked MCP conversion tests; do not require live MarkItDown in CI.

### Phase 3. Agentic Chat Toggle

Goal: add Codex-like tool-calling to normal Chat as an explicit per-chat Tools
toggle while preserving Direct Chat as the default.

Status: read-only contract slice implemented. Single Chat has an opt-in
Agentic tools drill-in in Chat Tools. When enabled, `/api/chat` routes that turn
through the agent pattern with a configurable low step cap, web/RAG/memory tools
gated by the existing Chat Tools switches, and enabled read-only MCP tools. The
transcript shows compact live tool-call cards and persisted history reloads the
trace.

Scope:

- Add `Tool calling` under the existing Chat Tools popover, default off. Done.
- Route enabled single-chat turns through a chat-compatible agent loop with a
  low step cap and visible tool-call cards in the transcript. Done.
- Persist tool trace metadata with the assistant message so reload remains
  understandable. Done.
- Add a drill-in panel for allowed tools, max tool steps, and approval policy.
  Max-step control and planned-mode labels are done; per-tool subset selection
  remains.
- Let users select a subset of read-only MCP tools instead of exposing every
  registered read-only MCP tool.
- Mutating tools require explicit approval and a separate UX before they are
  allowed in Chat.
- Add matching CLI follow-up design after the UI contract is stable; normal CLI
  chat stays non-agentic until explicitly opted in.

### Phase 4. MCP / Security Hardening

Goal: tighten host-executed MCP safety now that more chat surfaces may call
tools.

Status: warning/reporting and audit-test slices implemented. `/api/mcp/scan`
now separates blocking `issues` from advisory `warnings`, with a `warning_count`
for unsandboxed host execution, unreviewed configs, network/package-resolving
launchers, unpinned catalog packages, URL args, and env values passed to MCP
processes. Dev status surfaces both scan error and warning counts. Tests cover
startup failure status, failed MCP calls, protocol-level `is_error` results,
secret redaction, truncation, and audit write failure resilience. Markdown
rendering review confirms assistant markdown images render as inert labels
instead of remote loads, and links open with `rel=noreferrer`.

Scope:

- Add a stronger pre-enable safety check for reviewed catalog servers and
  custom MCP configs, including package/command provenance where practical.
  Partly done via scan warnings; package registry verification remains.
- Add clearer warnings for host execution, network-capable tools, secret env
  values, and mutating tools. Host/network/env warnings are done; Settings now
  shows per-server read-only/mutating counts, per-tool mutating labels, and
  stronger enable confirmation when mutating tools are registered.
- Review Markdown/link/image rendering CSP and stored-context injection tests.
  Renderer behavior is reviewed; broader CSP header work remains optional.
- Expand MCP audit tests around failed startup, failed tool calls, and redacted
  summaries. Done for startup status, failed calls, protocol errors, redaction,
  truncation, and audit write failure resilience.

### Phase 5. RAG Quality Follow-Up

Goal: improve retrieval precision and user confidence after Knowledge tags and
hybrid retrieval.

Status: eval/source-confidence slice implemented. Retrieval boosts exact
title/file/text matches and returns `match_reasons`; the Knowledge search UI
shows source/citation labels, reason badges, full-text hover titles, and
vector/lexical/rerank signal chips. The eval harness includes a `rag_quality`
dataset plus `rag-quality` preset for tag-scoped retrieval, exact-string facts,
multi-document disambiguation, converted Markdown, and retrieved-context attack
smoke checks.

Scope:

- Add optional reranking for ambiguous Knowledge corpora, preferably
  dependency-light first and model-assisted only when explicitly configured.
- Improve citation hovercards/source titles and make exact title/file matches
  more visible. Exact title/file/text badges and visible source/citation/signal
  chips are done; richer dedicated hovercard components remain optional.
- Add eval fixtures for tag-scoped retrieval, exact-string facts, multi-document
  diversity, and converted Markdown documents. Done via `rag_quality`.

### Phase 6. Memory Follow-Up Hardening

Goal: finish the most important Second Mind follow-ups before adding broader
automation.

Status: CLI project-memory scope slice implemented. The REPL supports
`/memory project on [path]` / `off`, memory list/search/add use the active
app/project scope, streamed `/api/complete` calls send `memory_scope` and
`memory_project_path`, and one-shot `aidir ask --memory` auto-detects a project
root from `.aidir/memory`, `.aidir`, or `.git`.

Scope:

- Improve project-memory auto-detection for CLI/project runs. Done for CLI
  chat/ask; broader project-aware preflight remains.
- Add broader memory-on/off eval fixtures and stored-context attack benches.
- Add graph/backlink UI follow-up if it can reuse existing note link APIs.
- Add model-assisted memory proposal design behind review/undo, not automatic
  writes.
