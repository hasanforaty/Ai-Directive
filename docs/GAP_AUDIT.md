<!-- AI-DOC
covers: cross-document implementation gap audit
directive: Update this audit when a gap is closed, reclassified, or when a new
           cross-cutting product/security gap is found during planning.
last-verified: 2026-06-28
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
- **AgentRouter raw auth failure**: AgentRouter token preflight failures are now
  surfaced through diagnostics, and chat/council/group rewrite
  `unauthorized_client_error` into an actionable provider message.

## Open Gaps

### 1. AI-planned workflow code can run on the host

Severity: high.

`/api/workflows/plan` allows the model to draft `code` steps. The workflow editor
requires the user to review before running, but the default runtime for workflow
code is a host subprocess unless `AIDIR_SANDBOX_CODE_STEP=1` and Docker is
available. That is acceptable for hand-written trusted workflow code, but it is
too easy for a user to treat "Build with AI" as safe automation and then run
model-produced Python on the host.

Relevant files: `backend/app/planner.py`, `backend/app/workflow.py`,
`frontend/src/components/WorkflowsPage.tsx`, `docs/backend/workflow.md`.

Recommended fix: fail closed for AI-generated `code` steps unless the Docker
sandbox is available, or mark generated code steps as requiring an explicit
"run on host" confirmation. The UI should show sandbox status next to any code
step before Run.

### 2. MCP catalog installs unsandboxed third-party code without a scan gate

Severity: high.

The MCP catalog is intentionally curated and warns that MCP servers run
unsandboxed, but Settings can install catalog entries and run discovery through
`npx`/`uvx` without the planned `mcp-scan` gate. Mutating MCP tools are approval
gated after discovery, but server startup itself is still host code execution.

Relevant files: `backend/app/mcp_catalog.py`, `backend/app/mcp_client.py`,
`frontend/src/components/SettingsPage.tsx`, `docs/backend/agent.md`.

Recommended fix: add an explicit trust confirmation before install, pin package
versions where possible, and add a scan/verify step before enabling a catalog
server. Until then, catalog installs should be described as "trusted local code",
not just "recommended tools".

### 3. Provider live smoke coverage is incomplete

Severity: medium.

Unit tests cover provider configuration and routing, but they do not prove that a
freshly saved provider key can complete a real request, that a selected free
OpenRouter model is currently usable, or that a gateway is rejecting this client
before chat. AgentRouter now has a preflight diagnostic, but OpenRouter
rate-limit/quota/upstream failures and direct-provider auth failures still need
a deliberate opt-in smoke path.

Relevant files: `backend/app/diagnostics.py`, `backend/app/model_runtime.py`,
`backend/app/providers/*.py`, `frontend/src/components/SettingsPage.tsx`,
`frontend/src/components/ModelsPage.tsx`.

Recommended fix: add an opt-in provider smoke command/API that classifies auth,
rate-limit, quota, upstream outage, unsupported-model, and client-rejected
failures without printing secrets. Paid/credit-consuming checks should require
explicit user intent and use tiny prompts.

### 4. Remote-node share panel cannot prove LAN reachability

Severity: medium.

The Settings panel now shows URL candidates and warns about `--host 0.0.0.0`,
but it cannot tell whether the backend is actually bound to a LAN interface or
whether the firewall allows the port. A user can still copy a correct-looking
URL that another computer cannot reach.

Relevant files: `backend/app/main.py`, `frontend/src/components/SettingsPage.tsx`,
`docs/REMOTE_NODES.md`.

Recommended fix: add serving diagnostics: listener bind address, current backend
port, last external self-check if available, and clearer launch instructions.

### 5. Provider route choice is visible but not decision-friendly

Severity: medium.

Duplicate upstream models remain correctly separate across local, direct cloud,
OpenRouter, AgentRouter, and remote-node routes. The UI labels routes, but it
does not yet help choose by price, free credit, latency, context length, tools,
vision, privacy, or user preference.

Relevant files: `backend/app/registry.py`, `frontend/src/components/ModelSelector.tsx`,
`frontend/src/components/ModelsPage.tsx`, `docs/ROADMAP.md`.

Recommended fix: add route preference metadata and filters/sort modes. Do not
auto-reroute hiddenly; keep explicit model ids.

### 6. Usage telemetry is still estimated and not aggregated

Severity: medium.

Streams emit estimated input/output tokens and duration, but provider-reported
usage/cost is not captured where available, and there is no per-conversation or
per-session aggregate. This is enough for rough visibility, not enough for
provider cost decisions.

Relevant files: `backend/app/main.py`, `frontend/src/components/ChatView.tsx`,
`cli/aidir/render.py`, `docs/ROADMAP.md`.

Recommended fix: capture LiteLLM/provider usage when present, keep estimates as
fallback, and add aggregate display for conversations, agents, and workflows.

### 7. Eval harness is runnable but not decision-grade

Severity: medium.

The eval harness exists, but `docs/backend/evals.md` still calls out the missing
negative-control dataset. Without negative controls and comparable reports, it
cannot yet answer whether council/group/team orchestration is worth its cost.

Relevant files: `backend/evals/*`, `docs/backend/evals.md`, `docs/ROADMAP.md`.

Recommended fix: add negative controls, stable report output, and model/provider
presets for local-vs-cloud and council-size sweeps.

### 8. API docs are human-readable but hard to mechanically verify

Severity: low.

`docs/API.md` compresses some rows (`GET/POST`, query suffixes, and path-var
aliases), so simple route-vs-doc checks report false positives. This makes it
easier for endpoint docs to drift without being noticed.

Relevant files: `docs/API.md`, `backend/app/main.py`.

Recommended fix: eventually split compressed rows into one exact method/path per
route, then add a small CI/doc check that every `@app.*("/api/...")` route appears
in the API doc.
