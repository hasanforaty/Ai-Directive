<!-- AI-DOC
covers: docs/ROADMAP.md, README.md roadmap section, cross-session planning
directive: Keep this roadmap current when priorities, phase boundaries, or
           cross-AI ownership rules change. Update README's public roadmap when
           user-visible milestones move.
last-verified: 2026-06-27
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
- MCP catalog, RAG phase 1, web grounding, workflows, agent/team pipeline.

The only untracked project file currently expected in the main checkout is
`DEBUG_ORCHESTRATOR_REPORT.md`, produced outside this lane. Do not stage it
unless the user explicitly asks.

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

### 2. OpenRouter Provider Support

Goal: add OpenRouter as a first-class cloud provider without flooding model
selectors with hundreds of entries.

Why:

- OpenRouter exposes many free models and paid models behind one OpenAI-compatible
  API.
- It is useful as a low-cost/default cloud fallback for users without local GPU
  capacity.
- Its catalog is large and changes often, so it needs live discovery plus
  curation/filtering instead of a static `CLOUD_CATALOG` dump.

Implementation plan:

1. Provider key plumbing: add `openrouter` to encrypted provider-key management
   (`OPENROUTER_API_KEY`) plus `AIDIR_OPENROUTER_BASE` defaulting to
   `https://openrouter.ai/api/v1`. Never commit temporary test keys.
2. Model discovery: add a provider module that fetches `GET /api/v1/models`,
   normalizes id/name/context/pricing/modality/tool-support metadata, and caches
   briefly so Settings/Models do not refetch on every render.
3. Catalog policy: show a small curated default set in selectors; put the full
   OpenRouter catalog behind the Models/Cloud management view with search,
   provider/family filters, and `free` / `paid` / `vision` / `tools` badges.
4. Free-first safety: auto-enable free text chat models only when practical;
   keep paid models disabled until the user explicitly activates them, with a
   visible paid warning before activation.
5. Routing: use stable internal ids like `openrouter/<model-id>` and resolve them
   through LiteLLM/OpenAI-compatible settings with the stored OpenRouter key.
6. Tests: mock the model-list endpoint, verify free/paid classification,
   activation filtering, `resolve()` output, and frontend build/typecheck. Use a
   temporary real key only for manual smoke tests, then rotate/delete it.

Owner/worktree: full-stack provider worktree. Do not overlap with unrelated
edits to `registry.py`, `config.py`, `frontend/src/api.ts`, `frontend/src/types.ts`,
or the Models/Settings cloud UI.

### 3. Remote Nodes Design

Goal: design multi-computer model routing before implementation.

Decision already made for v1 design:

- The initiating app owns context, conversations, summaries, agent steps, and
  workspaces.
- Remote nodes should be mostly stateless inference providers.
- Agent tools continue to execute on the initiating/controller app in v1.
- Authentication is mandatory before a node lists or runs models.

Scope:

- Write the node API, model-id scheme, token flow, CLI behavior, and explicit
  non-goals.
- Do not implement until the design is accepted.

Owner/worktree: docs/design worktree first.

### 4. Remote Nodes Implementation

Goal: let one AI Directive app use models hosted by several trusted AI
Directive nodes.

Phases:

1. Node registry + encrypted token storage.
2. Model discovery and `remote/<node>/<model>` IDs.
3. Routing through the existing model hub.
4. Settings UI and CLI display.
5. Hardening: timeouts, request limits, token rotation, warnings, audit events.

Owner/worktree: several sequential feature worktrees. Do not run in parallel
with unrelated edits to `registry.py`, `main.py`, `db.py`, `frontend/src/api.ts`,
or `frontend/src/types.ts`.

### 5. GitHub Role/Skill Import Review Pipeline (Merged)

Goal: allow discovery/import of roles and skills from GitHub without blindly
trusting them.

Scope:

- Fetch candidate files into a quarantine/review area.
- Parse frontmatter and body, surface provenance/license/source URL.
- Show diffs and warnings before install.
- Install only after explicit user approval.
- Never execute repo code as part of import.

Status: merged 2026-06-27. Backend preview/install APIs and Settings review UI
are in place. Future work can add curated remote source lists, search, and
batch review.

### 6. Evaluation Harness Expansion

Goal: make the eval harness useful for decisions, not just runnable.

Scope:

- Add at least one negative-control dataset where orchestration may regress.
- Add report output that is easy to compare across runs.
- Optionally add CLI/script presets for local-vs-cloud and council-size sweeps.

Owner/worktree: backend-only eval worktree.

## Parallel Work Rules For Upcoming Phases

- Use a new worktree for every independent phase or fix.
- A full-stack feature owns its API contract (`frontend/src/api.ts` and
  `frontend/src/types.ts`) in the same branch as the backend endpoint.
- Pure UI polish can run in parallel only when it consumes existing endpoints.
- Do not let two sessions edit the same route, table, or shared type at once.
- Merge only after relevant tests/builds pass; leave unrelated untracked files
  untouched.

## Recommended Immediate Start

Start with **Debug Orchestrator Report Triage** once the user says the report is
ready. If the report is not ready, start **OpenRouter Provider Support** next.
Remote Nodes Design remains the next large architecture phase after OpenRouter.
