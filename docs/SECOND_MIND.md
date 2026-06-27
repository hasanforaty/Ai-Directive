<!-- AI-DOC
covers: backend/app/memory.py, notes/memory APIs, memory UI, CLI memory commands
directive: Keep this design current when Second Mind storage, recall, extraction,
           UI, CLI behavior, or safety/eval rules change.
last-verified: 2026-06-30
-->

# Second Mind Memory

Second Mind is the durable cross-session memory system. It is not the existing
chat context window, conversation summary, Knowledge/RAG corpus, or Models memory
panel. Its job is retention, legibility, and steerability: users can see what the
app remembers, edit it, forget it, and understand why a note was recalled.

## Principles

- **Files are source of truth.** Notes are Markdown files with simple YAML-style frontmatter.
  SQLite stores derived indexes only: metadata, tags, links, embeddings, and
  recall audit rows.
- **Two scopes.** App/user memory lives in an app-managed notes directory.
  Project memory lives in a visible project-local directory such as
  `.aidir/memory/`. CLI runs detect project memory from the current working
  directory.
- **Explicit before automatic.** The backend ships create/search/recall before
  automatic memory writing. Auto-extraction must be reviewed/undoable.
- **Recalled notes are untrusted context.** Note bodies can be model-authored or
  chat-authored, so recalled text is wrapped as untrusted data before it reaches
  a model. Notes never become instructions.
- **No silent memory.** Runs that use memory show recalled note chips/trays and
  can disable memory for that run. Users can inspect and delete notes.
- **No accuracy claims without evals.** More memory can hurt if irrelevant
  context is injected. The product claim is continuity and control unless
  memory-on/off evals prove a task-specific quality gain.

## Phase Contract

### Phase 0 — Plan Sync

Persist this phase order in `docs/ROADMAP.md` and `README.md` so cross-session
work and context compaction do not lose the plan.

### Phase 1 — Design Spec

This document is the working contract. It defines storage, API, recall,
extraction, UI, CLI, safety, and evaluation expectations before implementation.

### Phase 2 — Backend MVP

Status: implemented as the first MVP.

Added `memory.py`, config knobs, SQLite index tables, and CRUD/search APIs:

- `AIDIR_MEMORY_DIR` / app memory root.
- Project memory root detection for `.aidir/memory/`.
- Markdown note file format:
  - frontmatter: `id`, `title`, `scope`, `project_path`, `tags`, `pinned`,
    `created_at`, `updated_at`, `source`, `source_ref`, `importance`;
  - body: user-editable Markdown.
- Derived SQLite tables for notes, recall audit rows, and reviewed proposals.
  Tags/links are currently JSON fields on `memory_notes`; lexical search is the
  MVP ranker and embeddings are later work.
- APIs to list, create, update, delete, search, and recall notes.
- Tests for file confinement, tag filtering, project isolation, search, delete,
  and re-indexing.

Phase 2 must not inject memory into model prompts automatically.

### Phase 3 — Explicit Recall Integration

Status: implemented for Chat, Council, Group, Compare, Agent, and CLI.

Add opt-in memory recall to Chat, Council, Group, Compare, Agent, and CLI:

- Request options support `use_memory`, `memory_tags`, and project scope where
  applicable.
- Recalled notes are inserted as a clearly labeled untrusted context block under
  a dedicated budget.
- Responses render memory source chips/trays with note title, score, and scope.
- CLI displays `Memory: app`, `Memory: project + app`, or `Memory: off`.
- Users can turn memory off per run.

### Phase 4 — Inspector UI And CLI Commands

Status: implemented as a first Memory page plus REPL and one-shot CLI commands,
including search, create/edit/delete, pin, export, and project indicators.

Add the visible management surface:

- Memory page/panel with search, tags, create/edit/delete, pin, source metadata,
  and recalled-this-turn details.
- Backlinks/wikilinks can be simple in this phase; graph view is later.
- CLI commands:
  - `/memory`
  - `/memory search <query>`
  - `/memory add`
  - `/memory off`
  - `/memory project on`
  - `/memory forget <id>`

### Phase 5 — Reviewed Auto-Extraction

Status: implemented as a reviewed proposal queue. Explicit extraction creates
proposals from `remember:` / `memory:` lines. Assisted extraction is available
only when the caller supplies `mode:"assisted"` and a `model_id`; it uses
`structured.complete_json` to propose ADD/UPDATE/DELETE/NOOP rows from completed
text, redacts secret-like values, and still requires user review/apply before
notes change. Automatic post-turn extraction remains future work.

After a completed turn or agent run, propose memory changes with
`structured.complete_json`:

- operations: `ADD`, `UPDATE`, `DELETE`, `NOOP`; `NOOP` produces no queue row;
- never store secrets, API keys, credentials, transient provider errors, or
  one-off task instructions by default;
- start in reviewed/pending mode, with approve/reject/undo;
- preserve provenance back to conversation/run id and message id when possible.

### Phase 6 — Eval And Safety Hardening

Status: first safety regression coverage is implemented for file-backed search,
delete/forget, prompt-injection spotlighting, proposal redaction/apply, REST
recall, and tool registration. The eval harness also ships a `memory_safety`
dataset plus `memory-safety` preset for memory-on/off, project-isolation, and
stored-context attack smoke checks.

Add regression coverage before treating memory as a default product surface:

- memory-on/off eval fixtures;
- prompt-injection tests where stored notes try to override instructions;
- project isolation tests;
- forget/delete tests that prove removed notes cannot be recalled;
- recall audit rows that store note ids, scores, and scopes, not prompt bodies.

Status update: backlinks/usage foundation is implemented. Note bodies with
`[[wikilinks]]` derive link metadata when explicit links are absent, and the API
can inspect backlinks/unlinked mentions plus recent recall audit events per note.

## Later Work

- React force-graph / Sigma graph view.
- Recursive backlinks and richer unlinked mention UI.
- HippoRAG/PPR multi-hop expansion.
- RAPTOR/reflection hub notes.
- MemGPT-style core/recall/archival paging tools.
- Anthropic-compatible `/v1/messages` local endpoint.
- RAG reranking and sqlite-vec scale pass.
