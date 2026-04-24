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

## Open Gaps

### 1. Group chat behaves like sequential critique, not a parallel room

Severity: high.

The current `group_chat` pattern runs participants one after another inside the
same user turn. Later participants see earlier same-round replies and are
prompted to agree/disagree with them, which makes the room behave like a
sequential critique chain. The UI then renders the consecutive participant
messages with Branch/Compare controls, which fits alternate answers or council
inspection better than an ongoing group conversation.

Expected product behavior: for a new user message, all group participants should
answer in parallel from the prior transcript plus the user's latest message.
Those replies become shared room memory only after the round completes, so the
next user turn can include what every AI said in previous rounds.

Relevant files: `backend/app/patterns/group_chat.py`, `backend/app/main.py`,
`frontend/src/components/ChatView.tsx`, `docs/ROADMAP.md`.

Recommended fix: redesign Group as a room transcript: parallel same-round model
calls, persisted per-participant replies, next-turn shared memory, and a
conversation-first UI with speaker bubbles/round grouping rather than default
Branch/Compare.

### 2. Docs/Web grounding controls are not shared across chat modes

Severity: medium.

The Chat header exposes Docs/Web toggles, but Council and Group do not. The
backend already supports grounding for `single_chat` and `council`, so Council
has a hidden capability gap. Group has both a UI and backend design gap: it
needs a clear policy for whether retrieved docs/web context is shared equally
with every participant in a round.

Relevant files: `frontend/src/App.tsx`, `backend/app/main.py`,
`backend/app/grounding.py`, `docs/ROADMAP.md`.

Recommended fix: move chat-time tools into a shared controls drawer available in
Chat, Council, and Group. Wire Council to the existing backend flags and define
Group grounding as one retrieved context block shared by every parallel
participant in the round.

### 3. Agent/workflow usage telemetry is not aggregated

Severity: medium.

Chat now has provider-reported token capture where available plus a
conversation aggregate. Agent runs and workflow runs still expose step durations
but do not aggregate model-token usage across the run, so longer autonomous jobs
still lack a cost summary.

Relevant files: `backend/app/patterns/agent.py`, `backend/app/workflow.py`,
`frontend/src/components/AgentPage.tsx`, `frontend/src/components/WorkflowsPage.tsx`,
`docs/ROADMAP.md`.

Recommended fix: propagate usage telemetry through agent/team/workflow model
calls and summarize it on run detail views.

### 4. API docs are human-readable but hard to mechanically verify

Severity: low.

`docs/API.md` compresses some rows (`GET/POST`, query suffixes, and path-var
aliases), so simple route-vs-doc checks report false positives. This makes it
easier for endpoint docs to drift without being noticed.

Relevant files: `docs/API.md`, `backend/app/main.py`.

Recommended fix: eventually split compressed rows into one exact method/path per
route, then add a small CI/doc check that every `@app.*("/api/...")` route appears
in the API doc.
