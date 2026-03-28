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
- File-backed agent skills, `use_skill` progressive disclosure, and Settings UI.
- MCP catalog, RAG phase 1, web grounding, workflows, agent/team pipeline.

The only untracked project file currently expected in the main checkout is
`DEBUG_ORCHESTRATOR_REPORT.md`, produced outside this lane. Do not stage it
unless the user explicitly asks.

## Recommended Order

### 1. Curated Skills Catalog

Goal: let users install reviewed starter skills from the app, matching the role
catalog experience.

Why first:

- It directly completes the skills work already merged.
- It is narrow: backend catalog + Settings UI + docs/tests.
- It gives the future GitHub-import pipeline a safer destination format.

Scope:

- Add reviewed skill catalog metadata and checked-in catalog SKILL.md files.
- Add API endpoints to list/install catalog skills into `AIDIR_SKILLS_DIR`.
- Add Settings cards for installable skills.
- Preserve the current safety rule: catalog entries are reviewed, project-owned
  seeds; arbitrary GitHub content is not installed directly.

Owner/worktree: one full-stack feature worktree.

### 2. Debug Orchestrator Report Triage

Goal: consume `DEBUG_ORCHESTRATOR_REPORT.md`, classify findings, and fix issues
one by one.

Scope:

- Read the report only after the user says it is ready.
- Split findings into independent fixes.
- Use one worktree per fix when files do not overlap.
- Prefer bugs/security/regression fixes over polish.

Owner/worktree: multiple small fix worktrees after triage.

### 3. GitHub Role/Skill Import Review Pipeline

Goal: allow discovery/import of roles and skills from GitHub without blindly
trusting them.

Scope:

- Fetch candidate files into a quarantine/review area.
- Parse frontmatter and body, surface provenance/license/source URL.
- Show diffs and warnings before install.
- Install only after explicit user approval.
- Never execute repo code as part of import.

Owner/worktree: backend/import pipeline first, then UI review surface.

### 4. Evaluation Harness Expansion

Goal: make the eval harness useful for decisions, not just runnable.

Scope:

- Add at least one negative-control dataset where orchestration may regress.
- Add report output that is easy to compare across runs.
- Optionally add CLI/script presets for local-vs-cloud and council-size sweeps.

Owner/worktree: backend-only eval worktree.

### 5. Remote Nodes Design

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

### 6. Remote Nodes Implementation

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

## Parallel Work Rules For Upcoming Phases

- Use a new worktree for every independent phase or fix.
- A full-stack feature owns its API contract (`frontend/src/api.ts` and
  `frontend/src/types.ts`) in the same branch as the backend endpoint.
- Pure UI polish can run in parallel only when it consumes existing endpoints.
- Do not let two sessions edit the same route, table, or shared type at once.
- Merge only after relevant tests/builds pass; leave unrelated untracked files
  untouched.

## Recommended Immediate Start

Start with **Curated Skills Catalog**. It is the smallest high-value phase that
finishes the current roles/skills story and creates the reviewed path needed
before any GitHub import work.
