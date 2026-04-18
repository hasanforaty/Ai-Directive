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
- Settings workspace section rail, direct primary section content, collapsed
  secondary catalogs/import panels, response profile control, and provider key
  management; Models → Cloud provider chips and high-contrast inactive toggles.
- Estimated usage telemetry for chat, CLI, and remote-node streams.
- Provider route clarity for duplicate upstream models across direct providers,
  OpenRouter, AgentRouter, local Ollama, and remote nodes.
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

### 1. Workflow Generated-Code Safety

Goal: close the highest-risk gap found in
[GAP_AUDIT.md](GAP_AUDIT.md): AI-planned workflow `code` steps can run on the
host unless the optional workflow sandbox is enabled.

Scope:

- Fail closed or require explicit user confirmation before running
  model-generated Python outside Docker.
- Surface workflow-code sandbox status in the Workflows UI before Run.
- Keep hand-written trusted workflow code usable, but make the risk visible.

Owner/worktree: workflow safety worktree; touches `planner.py`, `workflow.py`,
`WorkflowsPage.tsx`, and `docs/backend/workflow.md`.

### 2. MCP Catalog Trust Gate

Goal: close the second high-risk gap from
[GAP_AUDIT.md](GAP_AUDIT.md): one-click MCP catalog installs can start
third-party host code before any scan gate exists.

Scope:

- Add explicit trust confirmation before installing catalog MCP servers.
- Pin catalog versions where practical.
- Add a scan/verify hook or keep installed catalog servers disabled until the
  user explicitly enables them after reading the risk.

Owner/worktree: MCP Settings/backend worktree; avoid parallel MCP UI changes.

### 3. Live Provider Smoke / Error Diagnostics

Goal: catch real provider failures before the user discovers them in chat.
OpenRouter rate/quota/upstream failures and AgentRouter client rejections showed
that unit tests are not enough for cloud-provider readiness.

Scope:

- Add an opt-in smoke command/API for configured providers without printing
  secrets.
- Classify auth, rate-limit, quota, upstream outage, unsupported-model, and
  client-rejected failures.
- Test at least one activated OpenRouter free text route, AgentRouter preflight,
  direct keyed providers when present, and local Ollama.
- Keep paid/credit-consuming checks explicit and tiny.

Owner/worktree: provider diagnostics worktree; touches provider modules,
`diagnostics.py`, model runtime error classification, and possibly Settings /
Models UI.

### 4. Debug Orchestrator Report Triage

Goal: consume `DEBUG_ORCHESTRATOR_REPORT.md`, classify findings, and fix issues
one by one.

Scope:

- Read the report only after the user says it is ready.
- Split findings into independent fixes.
- Use one worktree per fix when files do not overlap.
- Prefer bugs/security/regression fixes over polish.

Owner/worktree: multiple small fix worktrees after triage.

### 5. Evaluation Harness Expansion

Goal: make the eval harness useful for decisions, not just runnable.

Scope:

- Add at least one negative-control dataset where orchestration may regress.
- Add report output that is easy to compare across runs.
- Optionally add CLI/script presets for local-vs-cloud and council-size sweeps.

Owner/worktree: backend-only eval worktree.

### 6. Provider Routing Policy

Goal: help the user choose between duplicate upstream models across direct
provider, OpenRouter, AgentRouter, local, and remote routes.

Scope:

- Keep distinct ids; do not merge routes.
- Add optional route preference metadata such as free-first, low-latency,
  high-context, tools, vision, or provider credit.
- Consider a picker sort/filter mode, not automatic hidden rerouting.
- Use usage telemetry and manual activation state as inputs.

Owner/worktree: frontend/backend model metadata worktree.

### 7. Usage Telemetry Upgrade

Goal: move beyond estimates where providers expose reliable usage/cost.

Scope:

- Capture provider-reported prompt/completion tokens when LiteLLM returns them.
- Add optional per-conversation/session aggregate usage display.
- Keep estimated usage as fallback for local Ollama and remote SSE streams.

Owner/worktree: model runtime + UI worktree.

### 8. Remote Nodes V2 Hardening

Goal: improve operational safety for multi-server use.

Scope:

- Per-node timeout and request-size limits.
- Node-side and controller-side audit events.
- Better last-check diagnostics and latency display.
- Serving bind/reachability diagnostics so users know whether a copied LAN URL
  can actually be reached from another computer.

Owner/worktree: remote-node focused worktree; avoid parallel edits to
`main.py`, `registry.py`, `db.py`, `frontend/src/api.ts`, and shared model types.

### 9. API Docs Mechanical Verification

Goal: make endpoint docs mechanically checkable.

Scope:

- Split compressed method/path rows into exact route rows where needed.
- Add a small route-vs-doc check for `@app.*("/api/...")`.
- Keep API docs useful for humans, not only machines.

Owner/worktree: docs/backend test worktree.

### 10. Curated Role/Skill Source Expansion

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

Start with **Workflow Generated-Code Safety**, then **MCP Catalog Trust Gate**.
These two are higher-risk than normal feature polish because they concern host
code execution. After those, resume **Debug Orchestrator Report Triage** once
the user says the report is ready; if the report is not ready, continue with
**Live Provider Smoke / Error Diagnostics** and then **Evaluation Harness
Expansion**.
