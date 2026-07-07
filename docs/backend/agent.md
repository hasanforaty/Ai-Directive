<!-- AI-DOC
covers: backend/app/patterns/agent.py, tools.py, sandbox.py, skills.py, skill_catalog.py, import_review.py, backend/skills/**/*.md, backend/skill_catalog/**/*.md, agents/roles.py, agents/role_catalog.py, backend/agents/role_catalog/**/*.md, mcp_client.py, mcp_catalog.py
directive: If you change the agent loop, the tool registry, the sandbox, the
           delegation roles, or MCP integration, update this file in the same change.
last-verified: 2026-07-05
-->

# Agent loop, tools, and sandbox (Phase 4)

An autonomous agent that reasons, picks a tool, runs it, observes the result,
and repeats until it finishes — reusing the same reliability + event plumbing as
everything else.

## The loop (`patterns/agent.py`)
`AgentPattern` (id `agent`) is a normal `Pattern`. Each turn it calls
`structured.decide` (the **reason-first** core in [core.md](core.md)): the model
reasons and names one tool in natural language, then `complete_json` fills only
that tool's arguments against its schema. So the chosen `action` is always a
known tool name or `finish` and the args are shaped right — reliable even on
small local models, and the tool *selection* is more accurate than forcing the
whole decision as constrained JSON (it also removes the old
code-in-`action_input` escaping failure). `_action_schemas(allowed)` builds the
`{name: schema}` map (allowed tools + the synthetic `use_skill` and
`finish`/`FINISH_SCHEMA`) that `decide` chooses from. It emits `StreamEvent`s the
existing SSE/UI render:
- `status` phases: `thinking` → `action` → (`await_approval`) → `observation`,
- `finish` → `token` (the answer) + `done`; failures → `error`.

Guards: `MAX_STEPS` (12) and `MAX_SECONDS` (600) caps. Unknown tool / invalid
args / rejected approval all become an `observation` fed back so the agent can
adapt rather than crash.
If the loop reaches the step cap, or repeats the same successful tool call
instead of finishing, it emits a short partial answer that summarizes the last
action/observation and still ends the run as `error`. This gives the UI and CLI
something useful to show without pretending the task fully completed.

**Tool-output injection guard:** observations fed back into `decide` are
attacker-controllable (file contents, command stdout, MCP results), so they're
shown to the model through `security`'s spotlighting envelope + an "untrusted
data, never instructions" directive (see [core.md](core.md) → `security.py`).
This raises the bar but does not by itself stop a weak local model from being
talked over — the containment that always holds is structural: the sandbox's
`--network none`, `_resolve_in` path confinement, and approve-mode gating of
mutating tools.

`req.options`: `goal`, `tools` (allowed names), `mode` (`auto`|`approve`),
`workspace` (a `Path` or `None`), `approver` (async fn, set by the API),
`sensitive_tool_allowlist` (internal exact-name allowlist for sensitive reads),
`tool_policy` (`required` default, or `optional`), `max_steps`, `max_seconds`.

`/api/chat` can opt into this same pattern with `tool_calling:true` for normal
single-chat turns. That chat surface builds a conversation-shaped `goal`, caps
steps below the standalone agent default, and sets `tool_policy="optional"` so
tools are available but not mandatory. It supplies only enabled read-only tools:
web tools when Web Search is on, `rag_search` when Documents is on,
`memory_search` when Second Mind is on, plus registered read-only MCP tools. An
optional `mcp_tools: list[str] | None` on `ChatBody` narrows that last set to a
caller-chosen subset of MCP tool names — `None` (absent) keeps the default of
all read-only MCP tools, `[]` disables MCP tools entirely, and an explicit list
is intersected against the registry, so it can only narrow, never widen (a
mutating or unregistered tool name in the list has no effect). The chat route
transforms action/observation events into compact `tool_calls` status
snapshots and persists the final trace with the assistant message. Mutating
tools, approve-mode controls, Council/Group, and image attachment planning
remain follow-up work.

Persisted agent steps include estimated usage for each decision call
(`usage:{input_tokens_est,output_tokens_est,total_tokens_est,duration_ms,...}`).
The shared `run_and_collect` helper used by delegation/team mode carries the
same per-step usage so a parent role step can expose a rolled-up session total.
These are estimates because the agent loop uses non-stream structured decisions.

## Skills (`skills.py` + `backend/skills/*/SKILL.md`)
Agent skills are reviewed, file-backed instruction packs loaded progressively by
the synthetic `use_skill` action. Built-ins live under `backend/skills/<name>/SKILL.md`;
local overrides/additions live in `AIDIR_SKILLS_DIR` (default `./skills`).
Each file has frontmatter plus a body:
`name`, `description`, `allowed_tools`, and optional `arguments`. The body can
use `$argument_name`, `$ARGUMENTS`, and `$SKILL_DIR` placeholders.

At runtime, `use_skill` renders exactly one skill into the agent prompt. Skills
are trusted project guidance, but they are still lower priority than system,
developer, and user instructions, and they **cannot grant tools**: if a skill
declares `allowed_tools`, the loop narrows the current tool list to the
intersection. This means a review skill can remove `write_file` from a run that
started with it, but it cannot add `run_command` to a read-only run. Loading a
skill is recorded as a normal agent step with observation
`{skill, loaded, allowed_tools, source}`.

`load_skills()` fails fast for broken checked-in built-ins and quarantines broken
local skills into `LOAD_ERRORS`. `GET /api/agent/skills` exposes installed skill
metadata and local errors; `POST /api/agent/skills/reload` reloads local files
without a backend restart. The reviewed skill catalog (`skill_catalog.py` +
`backend/skill_catalog/*/SKILL.md`) is a project-authored seed library exposed
through `/api/agent/skills/catalog`; installing one copies its SKILL.md into
`AIDIR_SKILLS_DIR` and reloads the normal skills registry. Catalog entries are
reviewed seeds with source/license metadata for provenance, covering security,
frontend, testing, research, eval design, API contracts, provider routing, RAG
ingestion, and bug reproduction. External GitHub
skills go through `import_review.py`: `POST /api/agent/imports/preview` fetches
one markdown file from `github.com` or `raw.githubusercontent.com` into
`AIDIR_IMPORT_QUARANTINE_DIR`, parses it with the same loader, and returns
warnings/diff/provenance. `POST /api/agent/imports/install` installs only that
quarantined candidate id and reloads the registry. The importer never clones
repositories and never executes repo code.

## Tools (`tools.py`)
One registry shared by the agent **and** the workflow `tool` step.
```python
@dataclass
class Tool: name; description; input_schema; run; mutates=False; run_async=None; sensitive_read=False; safe_read_context=None
@dataclass
class ToolContext: data=None; workspace: Path|None=None
```
`run(params, ctx)` returns a JSON dict; `run_async` is optional for tools with
real async/cancellable I/O. Callers should use `tools.run_tool(...)` so async
tools run directly and sync tools fall back to `asyncio.to_thread`.
`input_schema` describes the tool to the model and validates the agent's call.
`mutates=True` marks write/exec tools (gated by approve mode).
`sensitive_read=True` marks tools that can expose sensitive or broad local data.
The agent calls `sensitive_read_issue(tool, params, ctx)` before running those
tools. A sensitive read is allowed automatically only when the tool declares a
deterministic `safe_read_context` and the current call satisfies it, such as file
tools confined to a workspace, file reads/listing inside the project root, or
`rag_search` restricted to explicit Knowledge tags. Outside that narrowed
context, the call is fail-closed unless the run is in approve mode and the user
approves the step, or the exact tool name appears in the internal
`sensitive_tool_allowlist`. Approval uses the existing `await_approval` phase and
includes `sensitive_read:true` plus a clear `reason`. This does not replace path
confinement: `_resolve_in` still runs inside the tool and tool output remains
untrusted model input.
`_resolve_in(workspace, path)` enforces **mandatory**
path confinement: with a workspace (agent build/run) the path must stay inside
it; without one (workflow `tool` steps or explicitly approved/allowlisted
read-only agent tools), relative paths resolve from the default browse root,
preferring the project root when it is inside `BROWSE_ROOTS`. The resolved path
must land inside an allowed root (`browse_roots()` + `/tmp`/tempdir +
`WORKSPACES_DIR`) and must NOT touch the app's own tree (`BACKEND_DIR` —
source/DB/.env/venv) or credential files (`.ssh`/`.aws`/`.env`/`*.pem`…). This
closes a CWE-22 traversal where a workflow tool could read the DB or overwrite
source (RCE under `--reload`). Widen the roots via the `BROWSE_ROOTS` env var.
Built-ins: `read_file`
(sensitive read), `list_dir` (sensitive read), `write_file` (mutates),
`run_command` (mutates, sandbox-only),
`web_search` + `web_fetch` (read-only network, via `web.py` — SSRF-guarded,
size-capped, timeout'd; **not** in the default tool set, so an agent only gets
web access when the user selects it). See [core.md](core.md) → `web.py`.
`rag_search` (sensitive read-only retrieval over ingested documents, via `rag.py` —
returns hybrid-ranked passages with their source for citation, including
`score`/`vector_score`/`lexical_score`, and accepts optional `tags` to limit
retrieval to selected Knowledge scopes; also opt-in, not a default).
`solo_performance_prompt` (read-only model call) asks one selected model to
simulate a compact internal panel before returning one answer; use it for cheap
perspective checks when a full council is unnecessary.
`self_refine_prompt` (read-only model call) asks one selected model to draft,
critique, and revise; use it when polish or a second-pass check is worth the
extra calls.
`multi_agent_debate` (read-only model calls) runs selected members through an
answer/critique round and returns a judge verdict; use it only when the extra
call count is justified.
`self_moa_prompt` (read-only model calls) asks one selected model for several
independent candidate answers, then aggregates the best final answer; use it
when a full multi-model council is unnecessary but extra call budget is
acceptable.
`chain_of_agents_summarize` (read-only model calls) chunks long pasted text,
carries a compact running state, and synthesizes a final answer so oversized
inputs can be handled without sending one huge prompt.
`co_storm_scaffold` (read-only model call) creates a Co-STORM-style research
scaffold from a question and optional source notes: expert perspectives,
evidence gaps, report outline, and next sources to gather.

### MCP tools (`mcp_client.py`)
External **MCP** (Model Context Protocol) servers extend the *same* registry, so
the agent and workflows gain their tools for free. Local-first: zero-config unless
an MCP config file exists (`AIDIR_MCP_CONFIG`, default `backend/mcp_servers.json`;
see `mcp_servers.example.json`). Configured stdio servers use a
Claude-Desktop-style `mcpServers` map. File-level `enabled` is the default; the
runtime can persist a per-server override in the `settings` table as
`mcp_enabled:<server>`, so Settings can toggle servers without editing the JSON.

At startup and on Settings refresh/toggle, `mcp_client.sync()` removes only
previously registered `mcp__*` tools, then rediscovers the effectively enabled
servers and registers each tool as `mcp__<server>__<tool>`. Unknown MCP tools
default to `mutates=True`, but MCP `annotations.readOnlyHint=true` and a small
reviewed allowlist for common read tools (`git_status`, `git_log`, `git_diff`,
`get_current_time`, `sequentialthinking`) register as non-mutating so safe
workflow reads are not blocked by the mutating-tool gate. It tracks per-server
status (`connected`, `tool_count`, `error`) for `GET /api/mcp/servers`; a
disabled server stays disconnected with zero tools.
Before an enabled server starts, `validate_server_config()` runs a deterministic
local scan over the server name, command, args, and env. It rejects empty
commands, path-traversal names, shell interpreters for non-catalog configs,
shell metacharacters in the command string, remote `curl`/`wget | sh` launch
patterns, malformed `args`/`env`, control characters in args, NUL/oversized env
values, and suspicious secret-looking env keys unless they are explicitly
required by a reviewed catalog entry. It also emits non-blocking `warnings` for
the residual trust decisions a local scanner cannot prove: unsandboxed host
execution, custom/unreviewed configs, network/package-resolving launchers such
as `npx`/`uvx`, unpinned reviewed catalog packages, URLs in args, and env values
passed to the MCP process. `GET /api/mcp/scan` exposes the same scanner as a
safe report without starting servers, and Dev status marks MCP as `error` when
configured rows fail that scan while also showing warning counts. Rejections are
surfaced as the server status `error`; startup/refresh continues for other
servers.
Each call opens a short-lived stdio session (`asyncio.run` inside the threaded
sync `run`); the subprocess gets the MCP client's default environment plus only
the server's declared safe `env` entries, never the app's full secrets
environment. `npx` servers also get an app-owned npm cache
(`backend/data/npm-cache`) injected at launch, so catalog servers do not depend
on the user's global `~/.npm` permissions. Every MCP tool invocation writes a
best-effort row to `mcp_tool_calls` with server/tool, mutates flag, status,
short error, and bounded/redacted input/output summaries. Secret-looking keys
and bearer/token/password-shaped strings are redacted, large values are
truncated, and audit write failures are logged but never make the tool call
fail. Built-in tools are not audited through this table.
A server that fails to start is logged and surfaced in status with nested
`TaskGroup` errors unwrapped and captured stderr appended, but startup/refresh
continue for the rest.

`add_server(name, cfg)` / `remove_server(name)` read-modify-write the config file
(creating it on first add), so servers can be managed from the UI instead of
hand-editing JSON. **`mcp_catalog.py`** is a curated "recommended servers" seed
(git, github, sequential-thinking, memory, time, MarkItDown) with `to_config()`
building the stdio entry (pinned `version`, required `env`, and `npx` cache env);
`GET /api/mcp/catalog`, `POST /api/mcp/install`, and
`DELETE /api/mcp/servers/{name}` drive one-click add/remove. `POST /api/mcp/install`
requires explicit trust confirmation and writes catalog servers with
`enabled:false`, so install itself never starts `npx`/`uvx`; the user must review
the configured command and enable the server separately. Catalog configs include
an explicit `_aidir_catalog_review` marker that the scanner accepts only when the
server key and reviewed command/args still match the curated entry. The tracked
`backend/mcp_servers.example.json` is kept in the same catalog-generated shape
for the starter servers so a copied default config does not drift into a
"custom/unreviewed" Git check. Microsoft
MarkItDown is included as a document/URL-to-Markdown converter via
`uvx markitdown-mcp`, with its `convert_to_markdown` tool treated as read-only;
it still runs unsandboxed, so only enable it for trusted files and URLs.
SECURITY: MCP servers run **unsandboxed on the host** — the catalog is a seed
(verify/pin against the official registry), and the scan gate is a local trust
check, not a package audit.

## Sandbox (`sandbox.py`)
`run_in_sandbox(mount, cmd, stdin?, timeout?, image?, network=False)` runs a
command in a throwaway container: `--network none`, `--read-only` root +
`--tmpfs /tmp:rw,noexec,nosuid,size=256m` (no dropper-and-exec, no disk-fill),
`--ulimit nofile/nproc`, CPU/memory/pid caps, **`--cap-drop ALL`** and
**`--security-opt no-new-privileges`** (defense-in-depth — the code is just
Python and needs no capabilities), only the workspace mounted at `/work`.
Optionally runs as a non-root `--user` when `AIDIR_SANDBOX_USER` is set (off by
default — a forced uid can break `/work` writes on Linux). Returns
`{exit_code, stdout, stderr, duration, timed_out}`; raises only if Docker is
unavailable (`available()` caches the check). `run_python_step` wraps the
workflow `code` step. **The backend's API keys are never passed in (no `-e`), so
they're invisible to sandboxed code.**

`run_in_sandbox_async` and `run_python_step_async` are the cancellable variants.
They give Docker runs unique container names and kill those containers on
timeout or asyncio cancellation. Agent `run_command` and workflow `code` steps
use these async paths, so user cancellation stops the underlying Docker command
instead of only cancelling the API wrapper task.

`default_image()` chooses the image when a caller passes none: an explicit
`AIDIR_SANDBOX_IMAGE` wins; otherwise the data-capable `aidir-sandbox`
(`DATA_IMAGE`, built from `sandbox/Dockerfile` = pandas/numpy/matplotlib/scipy)
if it exists locally; else slim `python:3.11-slim`. Build it with
`sandbox/build.sh` so the data-analysis agent has pandas offline.

## Workspace + approval (wired in `main.py`)
`POST /api/agent/run` with `workspace:true` makes a folder under
`config.WORKSPACES_DIR/<session id>`, confines file tools to it, and enables
`write_file`/`run_command`. In `approve` mode each mutating call emits
`await_approval` and blocks on an `asyncio.Future` in `_agent_pending[sid]` until
`POST /api/agent/{id}/approve` resolves it (reject → fed back as an observation).
Sessions/steps persist in `agent_sessions` (see [DATA_MODEL.md](../DATA_MODEL.md)).

## Multi-agent: delegation (Phase A)
The agent can split work by delegating a sub-task to a focused **role**. Roles
are file-backed personas loaded by `agents/roles.py`: built-ins live in
`agents/personas/*.md`, and local overrides/additions can be placed in
`AIDIR_AGENT_ROLES_DIR` (default `agent-roles/` at the project root). Each role
file is frontmatter plus a body system prompt:
`name`, `description`, `tools`, and optional `model`. `ROLES` remains the
in-memory public registry (`name → Role`) used by the agent and team code. The
curated role catalog (`agents/role_catalog.py` + `agents/role_catalog/*.md`)
is a reviewed seed library exposed through `/api/agent/roles/catalog`; installing
one copies its markdown into `AIDIR_AGENT_ROLES_DIR` and reloads `ROLES`. The
starter set covers security, frontend, QA/debug, docs, prompts, product, API
contracts, provider routing, RAG curation, release readiness, and debate stances
(optimist, skeptic, devil's advocate, pragmatist) for council-seat viewpoint diversity.
External GitHub roles use the same quarantined `import_review.py` preview/install
flow described in the Skills section, with warnings for unknown or mutating tool
requests before the user approves install. The
`delegate` tool is registered in `tools.py` for discovery/schema (`{role, goal}`),
but the agent loop
**intercepts** `action == "delegate"` (it can't run via `tool.run` — it spawns
another async loop): `_run_subagent` runs a fresh `AgentPattern` with the role's
prompt + tools, the **same workspace**, the same `mode`/`approver` (so sub-agent
mutations still pause for approval), `role.model` when set or the parent model
otherwise, and `depth+1`. It returns
`{role, answer, steps}` as the delegate step's observation — sub-steps are nested
in that observation, not the parent log. If the child run errors or returns an
empty answer, the parent marks the delegate observation as an error. `MAX_DEPTH`
(2) caps nesting. Delegation is enabled by including `delegate` in the agent's
tool list (the API adds it by default).

`run_and_collect(req)` (module function) runs one agent loop to completion and
returns `{answer, steps}` — shared by `_run_subagent` (delegation) and the
team pattern (each member's turn).

## Multi-agent: team pipeline (Phase B)
`patterns/team.py` (`TeamPattern`, id `team`) runs a fixed role pipeline —
planner → (coder ↔ reviewer)×rounds → tester → summary — over one shared
workspace, threading each member's answer into the next member's prompt. Each
member is an `AgentPattern` sub-loop via `run_and_collect` using that role's
optional model override; after each review a
`structured.complete_json` verdict (`APPROVE_SCHEMA`) decides whether to loop
(bounded by `max_rounds`). It emits the same `{role, answer, steps}` observation
shape as a delegate step, so `/api/agent/run` (with `team:true`, which forces a
workspace) and the Agent UI render it unchanged.

## Data-analysis agent
Attaching `data_files` to `POST /api/agent/run` (host paths under the browse
roots) validates those paths before a session row is created, copies them into
the workspace before the background task starts, and primes a single agent with
the `data_analyst` role: inspect the CSV with pandas, write + run analysis
scripts in the sandbox, read real output/errors and iterate, and save charts as
`.png` in the workspace. This is the build/run loop aimed at data — it needs the
data-capable image (`default_image()` → `aidir-sandbox`). Charts are served by
`GET /api/agent/{id}/file?path=` and previewed inline in the UI. If workspace
preparation fails after session creation, the row is immediately marked `error`
instead of remaining `running`.

## Extending
- **New tool:** add a `Tool` in `tools.py` (set `mutates` correctly); it's
  instantly available to both the agent and the workflow tool step.
- **New role:** add a markdown file to `AIDIR_AGENT_ROLES_DIR` (or to
  `agents/personas/` for a built-in). It is immediately delegatable after the
  next backend start/reload and is shown in the lead's `delegate` catalog.
  Role markdown can narrow tools and optionally request a model, but it cannot
  create new tools. Update this doc when changing the role file schema.
- **New curated catalog role:** add reviewed markdown under
  `agents/role_catalog/` and metadata in `agents/role_catalog.py`; the Settings
  page can then install it into the user's local role directory.
- **New skill:** add `SKILL.md` under `AIDIR_SKILLS_DIR` for local use or
  `backend/skills/<name>/SKILL.md` for a reviewed built-in. Keep `allowed_tools`
  as narrow as practical; skills are for focused guidance, not broad personas.
- **New curated catalog skill:** add reviewed markdown under
  `backend/skill_catalog/<key>/SKILL.md` and metadata in `skill_catalog.py`; the
  Settings page can then install it into the user's local skill directory.
