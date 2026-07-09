<!-- AI-DOC
covers: backend/app/db.py
directive: If you add/alter a table or a db.py helper, update this file in the
           same change — keep the table list, columns, and notes accurate.
last-verified: 2026-07-09
-->

# Data model

One SQLite file at `backend/app/data/app.db` (`config.DB_PATH`). All access goes
through `db.py` — a thin function-per-query layer, no ORM. `init_db()` runs every
startup and is idempotent (`CREATE TABLE IF NOT EXISTS`). JSON-shaped columns are
stored as `TEXT` and (de)serialized in the helpers.

`PRAGMA user_version` is the schema guard. This checkout supports schema version
`10`; `init_db()` upgrades older DBs to that version and both startup and normal
connections refuse a DB whose `user_version` is newer than the code supports.
Startup also runs `PRAGMA quick_check` before applying any migrations so a corrupt
or unreadable DB fails clearly instead of being modified.

Before upgrading an existing older DB, `init_db()` writes a SQLite-native backup
with `VACUUM INTO` under `backend/app/data/backups/`. Backup names include the
source/target schema versions and a timestamp; if that path already exists, a
numeric suffix is added rather than overwriting it. Fresh DB creation does not
create a backup.

`_connect()` opens each connection with `foreign_keys=ON` and concurrency
PRAGMAs — `journal_mode=WAL`, `busy_timeout=5000`, `synchronous=NORMAL` — so the
several SSE patterns and the scheduler can read/write at once without hitting
"database is locked". WAL adds `app.db-wal` / `app.db-shm` sidecar files next to
the DB (both under the gitignored `data/` dir).

> **Migrations:** there is no external migration tool. Schema changes stay
> explicit in `init_db()`: update the `CREATE TABLE`/index script for fresh DBs,
> add any needed `ALTER` or backfill logic for existing DBs, then bump
> `SCHEMA_VERSION` so older DBs are backed up and marked upgraded.

## Tables

### conversations
A chat/council/group thread. `kind` (`chat` | `council` | `group`) keeps each
page's history separate. `system_prompt`/`temperature` hold optional
per-conversation behavior (Chat header → Persona; `PUT /api/conversations/{cid}`). `summary` + `summary_through` hold the rolling summary
(see `context.py`): `summary_through` is the last message id already folded in.

### messages
One turn. `role` (user/assistant), `content`, `model_id` (which model produced
it), and `meta` (JSON) — for council turns `meta` stores the full panel so the
turn can be re-expanded later; for user turns with chat uploads, `meta` stores
safe attachment metadata (`id,name,size,type,kind`) used by reloadable previews
and attachment cleanup; for grounded turns `meta` stores the `sources` (docs/web)
so citations reload with the message; agentic chat assistant turns may store
`tool_calls` (`id,step,tool,status,input?,output?,error?`) so read-only tool
traces reload with the answer; in-flight assistant turns store
`status:"running"` in `meta` and hydrate as `pending:true`, then the same row is
updated to `status:"done"` or `status:"error"` when the background chat run
finishes; assistant turns may also store `usage` with estimated
input/output/total tokens, optional provider-reported exact token fields,
`usage_source`, source-level usage slices, and duration for replayable cost
visibility. Cascades on conversation delete; the API deletes now-unreferenced
uploaded files separately.

Indexed by `conversation_id` (`idx_messages_conversation_id`) because conversation
loads, context building, attachment cleanup, and deletes all traverse messages by
conversation.

### settings
Key/value store. Notably `ollama_host` (UI-overridable Ollama URL) and
`library_seeded_names` (which catalog entries have been seeded — see
`seed_library`, so user removals aren't resurrected on upgrade). It may also
hold `node_serving_token_ciphertext`, the encrypted serving token used by
`/api/node/*` when `AIDIR_NODE_TOKEN` is not set. That token uses
`AI_DIRECTIVE_SECRETS_KEY`; the plaintext is returned only once during rotation.

### provider_secrets
Encrypted cloud-provider API keys, one row per provider (`openai`, `anthropic`,
`gemini`, `ollama`, `openrouter`, plus custom provider profile ids such as
`agentrouter`). Columns: `provider`, `env_name`, `ciphertext`, `updated_at`.
Ciphertexts are encrypted with the backend env value `AI_DIRECTIVE_SECRETS_KEY`;
the key itself is never stored in SQLite. If the env value is missing or changed,
stored keys remain present but locked/unusable until the original value is
restored.

### provider_profiles
Declarative custom cloud-provider definitions imported from JSON. Columns:
`provider` (profile id), `label`, `profile_json` (normalized schema v1 JSON),
`created_at`, and `updated_at`. Profiles are configuration only, not executable
plugins. V1 supports OpenAI-compatible providers with bearer auth, a base URL,
and either static model rows or a basic OpenAI-style models endpoint. Deleting a
provider profile also deletes its encrypted row from `provider_secrets`.

### api_connections
Connection Control / API Gateway route definitions. Columns: `id`, display
`name`, `token_hash` (PBKDF2-SHA256; plaintext tokens are never stored),
`token_prefix` for user-visible identification, `enabled`, `api_style`
(`openai` | `anthropic` | `both`), unique `model_alias`, `route_type`
(`chat` | `council` | `group` | `workflow` | `agent`), `route_config` JSON,
`limits` JSON, `token_rotated_at`, `created_at`, and `updated_at`.

Normal list/get helpers intentionally remove `token_hash` and expose only
`token_configured` plus the prefix. Internal gateway authentication uses a
separate auth-row helper and strips the hash before returning a matched
connection.

### api_connection_events
Safe audit rows for future provider-compatible gateway calls. Columns:
`id`, nullable `connection_id`, `connection_name`, `model_alias`, `route_type`,
`status`, redacted/truncated `error`, optional `latency_ms`, `usage` JSON, and
`created_at`. Prompt bodies, response text, plaintext tokens, and token hashes
must not be stored here.

### embed_chats
Public website widget definitions bound to exactly one Connection Control route.
Columns: `id`, display `name`, `public_key_hash` (PBKDF2-SHA256; plaintext
`embed_...` keys are never stored), `public_key_prefix`, `enabled`,
`connection_id` (`api_connections.id`, cascade delete), `allowed_origins` JSON
array, `widget_config` JSON (title/welcome/visual metadata), `limits` JSON
(`max_messages`, `max_request_bytes`, `max_prompt_chars`), `key_rotated_at`,
`created_at`, and `updated_at`.

Normal list/get helpers strip `public_key_hash` and expose
`public_key_configured` plus the prefix. Internal embed authentication uses a
separate auth-row helper and returns only a matched safe row. Public widget calls
record usage/errors through the bound `api_connection_events` route row, adding
safe metadata such as `embed_chat_id` and origin to the usage JSON.

### embed_chat_transcripts
Optional retained conversation rows for embedded website widgets. Rows are only
written when an embed chat's `limits.retain_transcripts` is true. Columns:
`id`, nullable `chat_id`, `chat_name`, nullable `connection_id`,
`connection_name`, `origin`, `session_id`, `status`, bounded/redacted
`user_message`, bounded/redacted `assistant_response`, bounded/redacted `error`,
source summaries JSON, usage JSON, and `created_at`. The backend prunes old rows
after each retained widget call using `limits.max_transcript_rows` and
`limits.max_transcript_storage_kb`, keeping at least the newest row. Deleting an
embed chat cascades its transcripts.

### remote_nodes
Controller-side trusted AI Directive node definitions. Columns: `id`, unique
`slug`, display `name`, `base_url`, encrypted `token_ciphertext`, `enabled`,
`timeout_seconds`, `max_request_bytes`, `last_status`, `last_error`,
`last_checked_at`, `last_latency_ms`, `last_model_count`, `created_at`, and
`updated_at`.
The API never returns `token_ciphertext`; it returns `token_configured` instead.
Remote node tokens use the same `AI_DIRECTIVE_SECRETS_KEY` encryption helper as
provider keys. If the env value is missing, new node writes and token updates are
rejected rather than storing plaintext.

### remote_node_events
Safe audit rows for controller checks/completions and node-side served
completions. Columns: `id`, nullable `node_id`, `node_slug`, `event`, `status`,
`error`, `latency_ms`, `model_count`, and `created_at`. Prompt bodies, response
text, bearer tokens, and token ciphertext are never stored here.

### mcp_tool_calls
Best-effort audit records for external MCP tool invocations. Columns: `id`,
`server`, `tool`, `mutates`, `status` (`ok` | `error`), nullable short `error`,
bounded/redacted `input_summary`, bounded/redacted `output_summary`, and
`created_at`. Indexed by `created_at` and `(server, tool)` for later agent or
workflow visibility. These rows intentionally store summaries only: secret-looking
keys/values are redacted and large payloads are truncated before insert. Audit
write failures are swallowed by the MCP client so tool-call success/failure
semantics are unchanged.

### workflows / workflow_steps / workflow_runs
A workflow has ordered `workflow_steps` (`type` ai|code|tool|council|map|loop,
`config` JSON, optional `input_schema` JSON contract metadata, enforced
`output_schema` JSON) and a cron `schedule`. Each execution is a
`workflow_runs` row; `log` is the JSON per-step record the UI polls
(`{label,type,input,output,error,status,started_at,duration}`). Status:
running | ok | error | cancelled.

### schemas
Reusable JSON schemas for workflow step output (the schema library). `schema` is
the JSON-Schema text.

### agent_sessions
One agent run (Phase 4). Columns: `goal`, `model_id`, `mode` (auto|approve),
`workspace` (build/run folder path, or NULL), `status`
(running|await_approval|ok|error|cancelled), `steps` (JSON list of
`{step,thought,action,action_input,observation,status}`), `answer`, `error`,
timestamps. **Design note:** steps are one JSON column (mirroring
`workflow_runs.log`), not a separate `agent_steps` table — simpler and the UI
treats it the same way. If multi-agent needs parent/child links, add a
`parent_id` column here.

### tts_voices
The voice bank for the TTS modality (Phases 1–2). One row per **saved** voice:
`name`, `kind` (`designed` | `cloned`), `instruct` (designed: the voice
description; cloned: the reference transcript), `model` (Qwen3-TTS size hint),
`seed` (optional, for reproducible renders), `asset_path` (cloned only: the
stored reference-audio clip under `VOICE_ASSETS_DIR` — never exported),
`sensitive` (1 for cloned voices — never exported over the API), `created_at`.
Presets are **not** stored here — they come live from the ComfyUI node. Voices
are addressed by id elsewhere as `designed:<id>` / `cloned:<id>` (`preset:<name>`
for node presets). Helpers: `list_tts_voices`, `get_tts_voice`,
`create_tts_voice`, `delete_tts_voice`. Additive table — created idempotently by
`init_db()` with no `SCHEMA_VERSION` bump; the produced audio is never persisted
(see [backend/tts.md](backend/tts.md)).

### library
The persistent, user-editable model list for the "Add AI" page. Seeded once from
`catalog.CATALOG`; `source` is `seed` | `user`. Columns mirror a catalog entry
(name, label, params, size_gb, min_ram_gb, family, tags JSON, description).

### rag_documents / rag_chunks / rag_tags / rag_document_tags
The RAG corpus (see `rag.py`). `rag_documents(id, title, source, embedding_scheme, created_at)` is
one ingested document (`embedding_scheme` records the model + task-prefix
scheme its vectors were produced with — `<model>|prefix` or `<model>|plain`,
`''` for pre-scheme rows; `POST /api/rag/reindex` re-embeds stale docs); `rag_chunks(id, doc_id→documents, ordinal, text,
context, embedding, dims)` holds its overlapping text chunks, each with its embedding as a
**JSON float array** in `embedding` (vectors live in the existing SQLite — no
second datastore). Two derived SQLite indexes support candidate narrowing at scale: `rag_fts`
(FTS5 over chunk text/title/source, rowid = chunk id, backfilled at
`init_db`) and `rag_vec` (a `sqlite-vec` vec0 table, cosine metric, created
lazily per embedding dimension and rebuilt on model switch; absent when the
extension can't load — retrieval falls back to the full scan).
`messages_fts` (FTS5 over message content, rowid = message id, backfilled at
`init_db`, maintained by add/update/delete_message and delete_conversation)
powers `GET /api/conversations/search`.
`rag_tags(id, name, created_at)` stores normalized tag names,
and `rag_document_tags(doc_id, tag_id)` is the many-to-many assignment table.
Retrieval loads chunks and ranks by cosine in Python, optionally filtering to
documents with selected tags; the sqlite-vec scale path would replace the
`embedding` column with a vec0 virtual table. `delete_rag_document` removes a doc
and its chunks/tag assignments.

### memory_notes / memory_recall_events / memory_proposals
Second Mind memory uses Markdown files as the source of truth and SQLite as a
derived index/review queue. `memory_notes` stores one indexed note:
`id`, `title`, `scope` (`app` | `project`), optional `project_path`, file
`path`, `body`, JSON `tags`/`links`, `pinned`, `importance`, optional
`source`/`source_ref`, timestamps, file `mtime`, and `content_hash`.
`memory_recall_events` records explicit recall operations with the query, note
ids, score map, scope/project, and timestamp. It does not store model prompts or
answers. `memory_proposals` stores reviewed auto-extraction candidates:
`status` (`pending` | `applied` | `rejected`), operation, optional target
`note_id`, JSON payload, reason, source/source_ref, and decision timestamps.
Applying a proposal writes the Markdown note first, then marks the proposal
applied.
