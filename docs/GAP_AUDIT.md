<!-- AI-DOC
covers: cross-document implementation gap audit
directive: Update this audit when a gap is closed, reclassified, or when a new
           cross-cutting product/security gap is found during planning.
last-verified: 2026-06-29
-->

# Logical Gap Audit

This file tracks gaps where the code works as implemented, but the product
behavior, docs, or safety model can mislead a normal user or future AI session.

## Fixed During 2026-06-28 Audit

- **Serving-node share UX**: Settings now has a "Share this computer" panel under
  Remote nodes. It shows LAN URL candidates, token source/status, can generate or
  rotate a Settings-managed encrypted token, and returns that plaintext token only
  once for copying. `AIDIR_NODE_TOKEN` still wins when set.
- **Remote-node docs drift**: `README.md`, `docs/ROADMAP.md`,
  `docs/REMOTE_NODES.md`, `docs/API.md`, `docs/DATA_MODEL.md`,
  `docs/backend/core.md`, and `docs/frontend.md` now describe the implemented
  serving-node token flow instead of treating it as future work.
- **Settings / Models UX polish**: Settings now has a section rail with primary
  content shown directly, cloud API keys are collapsed/scrollable, secondary
  role/skill/MCP catalogs stay collapsed, Models → Cloud has provider chips, and
  inactive cloud-model toggles remain visible. This is no longer a standalone
  remaining phase; future UI work should be scoped to specific feature gaps.
- **AgentRouter built-in provider path**: AgentRouter is no longer a Python
  provider integration. It is supplied as `provider-profiles/agentrouter.json`
  and uses the generic provider-smoke classifier for auth/client rejection
  diagnostics after import.
- **AI-planned workflow code host execution**: Planner-created top-level and
  nested `map` Python steps are tagged with `generated_by: "ai_planner"`.
  Workflow runs block those steps from host subprocess fallback unless the
  Docker workflow-code sandbox is active or the user explicitly allows host
  execution for that run. The Workflows UI shows sandbox status and per-step
  warnings.
- **MCP catalog host-code startup**: Catalog installs now require explicit trust
  confirmation, reject duplicate overwrites, and write recommended servers as
  disabled. Install no longer starts `npx`/`uvx`; the user must review the
  command and enable the server separately, with a second confirmation in
  Settings.
- **Provider live smoke coverage**: `/api/dev/provider-smoke` can run one
  user-selected live completion check with auth/rate-limit/quota/upstream/etc.
  classification, paid-route opt-in, and recent result history. The Dev page
  exposes it alongside server diagnostics and local test commands.
- **Eval harness decision quality**: The eval harness now includes the
  `misleading_consensus` negative-control dataset, stable JSON/Markdown report
  output, repeatable presets, and tests that catch council regressions.
- **Provider route choice**: Model rows now expose stable `route_tags` for local,
  remote-node, direct cloud, gateway, free/paid, tools, vision, high-context, and
  privacy/no-key distinctions. The model picker adds route filters and the
  Models Cloud tab shows route decision badges, while keeping every provider
  route as an explicit, separate model id.
- **Chat usage telemetry**: LiteLLM streams request provider usage when
  supported, the backend merges exact provider tokens into the final usage frame
  while keeping estimates as fallback, ChatView shows per-message and
  conversation-level usage totals, and the CLI prints exact vs estimated usage.
- **Remote Nodes V2 hardening**: Configured nodes now have per-node timeout and
  max request-size policy, controller-side oversized requests fail before prompt
  forwarding, checks persist latency/model count, Settings shows serving
  warnings and recent safe audit events, and both controller/node completion
  paths write audit rows without prompt bodies or tokens.
- **Group room semantics**: Group chat now runs same-round participant replies
  in parallel from the same transcript snapshot, persists replies for later
  room memory, and renders the round as a room transcript by default instead of
  a council-style branch picker. Regression coverage verifies participants do
  not see same-round replies.
- **Docs/Web controls across chat modes**: Chat, Council, and Group now share a
  compact Tools popover for Docs/Web grounding. Council uses the existing
  backend grounding flags; Group shares one retrieved context block across every
  parallel participant in the round and persists source chips per reply.
- **Agent/workflow usage telemetry**: Agent decision steps, delegated/team
  sub-agent steps, and model-bearing workflow steps now persist estimated usage
  in their existing JSON logs. Agent/workflow run detail and history payloads
  expose rollups, and the UI renders compact usage chips. Provider-exact tokens
  remain chat-only until non-stream structured calls expose provider usage.

## Fixed During 2026-06-29 Audit Follow-Up

- **Direct model-download URL safety**: `/api/models/download` now treats direct
  GGUF URLs as untrusted network input. The downloader rejects non-public
  http(s) targets, re-checks each redirect hop with the same SSRF guard used by
  web fetch, uses a bounded read timeout, and refuses files above
  `MODEL_DOWNLOAD_MAX_BYTES`.
- **Agent data-file setup consistency**: `/api/agent/run` now validates attached
  `data_files` before creating an agent session row. If workspace preparation
  fails after session creation, the row is immediately marked `error` instead of
  staying `running`.

## Open Gaps

### 1. Workflow mutating tools are not approval-gated

Severity: medium.

Workflow `tool` steps can call `mutates=True` tools such as `write_file`,
`run_command`, or MCP tools without the agent approval gate. This is especially
important for scheduled workflows because they can run later without a human
watching the tool choice.

Relevant files: `backend/app/workflow.py`, `backend/app/tools.py`,
`frontend/src/components/WorkflowsPage.tsx`.

Recommended fix: add workflow-level mutation policy. A practical first version
is to reject mutating tool steps unless the workflow/run is explicitly trusted,
and to keep scheduled runs disabled for untrusted mutating workflows.

### 2. Web grounding failure can degrade into an ungrounded answer

Severity: medium.

When `use_web:true` is requested and search fails or is unavailable, the backend
can emit a source error but still send the original user prompt to the model.
That lets the model answer normally even though the user requested grounded web
search.

Relevant files: `backend/app/grounding.py`, `backend/app/main.py`,
`frontend/src/components/ChatView.tsx`.

Recommended fix: fail the turn before generation when requested grounding has
no usable context, or prepend an explicit retrieval-failed instruction that
prevents pretending the answer is web-grounded.

### 3. Mobile composer and memory summary still clip on narrow screens

Severity: medium.

The desktop UI is stable, but narrow mobile viewports can still clip the chat
composer controls and the Models memory summary row.

Relevant files: `frontend/src/components/ChatView.tsx`,
`frontend/src/components/MemoryPanel.tsx`.

Recommended fix: split secondary composer controls onto a compact second row or
menu on small breakpoints, and let the memory summary wrap/truncate with the
progress bar on its own line.

### 4. Cloud model activation API accepts unknown ids

Severity: low.

`PUT /api/models/cloud` trusts the UI and can persist arbitrary ids into the
enabled/disabled settings sets.

Relevant files: `backend/app/main.py`, `backend/app/registry.py`,
`backend/tests/test_cloud_models.py`.

Recommended fix: validate the requested id against `list_cloud_catalog()` before
persisting and return `404` for unknown/non-cloud ids.

### 5. Workflow planner can misplace `output_schema`

Severity: medium.

The planner can put `output_schema` inside an AI step's `config` object even
though the workflow engine reads it from the top-level step field.

Relevant files: `backend/app/planner.py`, `backend/app/workflow.py`,
`backend/tests/test_planner.py`.

Recommended fix: expose top-level `output_schema` in the planner schema,
normalize misplaced `config.output_schema` for compatibility, and add a
regression test.

### 6. Run cancellation may not kill blocking subprocess/container work

Severity: low.

Cancelling a workflow or agent task cancels the asyncio task, but blocking
`subprocess.run`/Docker work running inside `to_thread` may continue until exit
or timeout.

Relevant files: `backend/app/main.py`, `backend/app/sandbox.py`,
`backend/app/workflow.py`, `backend/app/tools.py`.

Recommended fix: use cancellable subprocess/container management with process
handles or named Docker containers that can be killed on cancel.

### 7. Architecture and README docs lag newer subsystems

Severity: low.

Module-level docs are current, but the top-level architecture map and parts of
README can lag newer systems such as MCP, RAG, grounding, diagnostics,
observability, provider profiles, and remote nodes.

Relevant files: `docs/ARCHITECTURE.md`, `README.md`.

Recommended fix: refresh the architecture map and public README overview after
the current hardening pass.
