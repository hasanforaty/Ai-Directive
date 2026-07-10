<!-- AI-DOC
covers: backend/app/main.py (all @app routes)
directive: If you add, remove, or change an endpoint (path, method, body, or
           response shape), update this table in the same change.
last-verified: 2026-07-10
-->

# HTTP / SSE API

All routes are defined in `backend/app/main.py`. Product routes are prefixed
`/api`; compatibility routes can live at their expected external path such as
`/v1/messages` or `/v1/chat/completions`. Request bodies are Pydantic models in
the same file. Two streaming styles:
**SSE** (`text/event-stream`, frames are `data: {json}\n\n`) and **background +
poll** (POST starts a task and returns a record; the client polls a GET).

## Meta / models
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | liveness + ollama reachability |
| GET | `/api/diagnostics` | first-run readiness: `{ok, running_in_docker, ollama, cloud, checks[]}` — each check is `{id, level: ok\|warn\|error, title, detail, fix?, fix_action?}`; `fix_action` (e.g. `set_ollama_host` → `host.docker.internal`) is one-click-applicable |
| GET | `/api/dev/status` | developer dashboard data: health, service checks (`backend`, `ollama`, `searxng`, `sqlite`, sandbox, MCP, remote nodes, cloud keys), diagnostics, provider key status, model counts by provider, recent MCP tool-call audit summaries, recent provider-smoke results, and local test commands. SearXNG probes use the configured web timeout, report timeout class names instead of empty errors, and classify slow successful probes as `warn`/`slow`. Does not call live model providers |
| POST | `/api/dev/provider-smoke` | opt-in live completion smoke for one selected model: `{model_id, allow_paid:false, timeout_seconds:20}` → `{ok, category, message, duration_ms, provider, checked_at}`. Paid models require `allow_paid:true` |
| GET | `/api/models` | local + cloud + reachable remote-node models, each `{id,label,provider,type,available,chat}` plus optional metadata (`free`, `paid`, `vision`, `tools`, `context_length`, `upstream_provider`, `route_tags`, `remote`, `node_slug`, `node_name`, `node_model_id`); `route_tags` are explicit chooser hints such as `local`, `direct`, `gateway`, `free`, `paid`, `tools`, `vision`, `high-context`, `private`; `chat:false` = embedding-only model, hidden from chat selectors & planner; deactivated/default-off cloud models excluded; remote ids are `remote/<node_slug>/<node_model_id>` |
| GET | `/api/models/cloud` | every available cloud model (Ollama Cloud + OpenRouter + keyed providers OpenAI/Anthropic/Gemini + imported custom provider profiles such as `provider-profiles/agentrouter.json`), incl. deactivated/default-off, with `enabled`, `route_tags`, and optional provider metadata — for the Models page; empty without any cloud key |
| PUT | `/api/models/cloud` | `{id, enabled}` activate/deactivate a known cloud model from `GET /api/models/cloud` (404 for unknown/non-cloud ids; deactivated → out of the pickers) |
| GET | `/api/node/health` | bearer-token protected remote-node liveness: `{ok,node:{id,name,version,protocol_version},time}`; 503 until `AIDIR_NODE_TOKEN` or a Settings-managed serving token is configured |
| GET | `/api/node/models` | bearer-token protected list of chat-capable node-local models; excludes unavailable, embedding-only, and already-remote ids |
| POST | `/api/node/complete` | bearer-token protected **SSE** single-model completion for trusted controllers: `{messages, model_id}`; `model_id` must be node-local, not `remote/...`; emits the same final usage status frame as `/api/complete` |
| POST | `/v1/messages` | Anthropic-compatible messages adapter for external clients. With a Connection Control gateway token, `model` is resolved as the exposed alias and can route through `chat`, `council`, `group`, or `workflow`; otherwise it falls back to the legacy `AIDIR_ANTHROPIC_COMPAT_TOKEN` local-Ollama adapter. Accepts `{model, system?, messages, stream?}`, returns Anthropic-style message JSON or Anthropic-style SSE events. **Image input**: when the route sets `route_config.allow_images` and the target model is vision-capable, base64 `image` blocks on the last user turn are forwarded (chat route only); otherwise images are dropped and text is used. **Document input**: with `route_config.allow_files`, base64 `document` blocks (pdf/docx/xlsx/text) on the last user turn are text-extracted server-side and injected into the prompt — works for any model |
| POST | `/v1/messages/count_tokens` | Anthropic-compatible token-count endpoint for Claude Code-style clients. Uses the same gateway or legacy Anthropic auth path as `/v1/messages`, accepts `{model, system?, messages}`, and returns `{input_tokens}` from AI Directive's local estimator without calling a model |
| GET | `/v1/models` | OpenAI-compatible model list for Connection Control tokens. Requires `Authorization: Bearer <gateway-token>` and returns only that token's exposed alias as a provider-style model row |
| POST | `/v1/chat/completions` | OpenAI-compatible chat completion for Connection Control routes. Requires a gateway bearer token, accepts `{model, messages, stream?, temperature?, max_tokens?}`, resolves `model` as the exposed alias, runs the configured internal `chat`, `council`, `group`, or `workflow` route, returns one OpenAI-style final response plus `{choices,usage}`, and records a redacted gateway audit event. Streaming emits final-text-compatible OpenAI SSE chunks plus `[DONE]`. The connection's `route_config` can opt into `system_instruction`/`directive` (prepended as a system message), `use_docs`, `doc_tags`, `use_memory`, `memory_scope`, `memory_project_path`, `memory_tags`, `memory_mode`, `memory_turns`, `use_web`, fixed `fetch_urls`, `allow_images`, and `allow_files`; source audit summaries omit retrieved text. **Image input**: with `allow_images` and a vision-capable model, base64 `data:` `image_url` parts on the last user turn are forwarded as multimodal content (chat route only, ≤10 images); remote-URL images and non-vision models fall back to text, and the audit stays content-free. **Document input**: with `allow_files`, base64 `file` parts (OpenAI `file.file_data` data URL) — pdf/docx/xlsx/text — on the last user turn are **text-extracted server-side** (pypdf/python-docx/openpyxl) and injected into the prompt, so files work for **any** model; base64 only (no remote fetch), chat route only, ≤5 files, extracted text capped, audit content-free. Document-grounded routes are one model call by default. Owners can add a second verifier call with `grounding_verifier_mode:"auto"\|"strict"` plus `grounding_verifier_model`; `auto` skips obvious non-source-dependent turns, while `strict` requires the verifier model and verifies every document answer. Verifier audits use `grounding_verifier:{support_level:direct\|partial\|unsupported\|not_applicable,...}`. Legacy `strict_grounding` is still understood. `limits` can enforce `max_request_bytes`, `max_prompt_tokens`, `max_runtime_seconds`, `max_calls_per_window` + `window_seconds`, and `allow_paid:false` for explicit paid-model blocking. Council returns the judge response; Group returns joined participant replies unless `response_mode:"participant"` and `final_participant` are configured; Workflow maps the latest prompt to `input_key` (default `prompt`) and returns `output_path`/`output_field` when configured. Unknown fields, alias mismatches, and unsupported route types are rejected explicitly |
| POST | `/v1/audio/speech` | OpenAI-compatible **text-to-speech** for a Connection Control route whose `route_type` is `tts`. Requires a gateway bearer token; accepts `{model (alias), input, voice?, response_format?, speed?, seed?}` and returns the raw audio bytes (`Content-Type` from the produced format; `X-Voice-Id`/`X-Voice-Seed` headers). `route_config` gates voices: a `voices` allow-list, `default_voice`, and `allow_cloned` (cloned voices are refused unless true; with no allow-list only `preset:` voices are permitted). `response_format` `mp3`/`flac` selects the ComfyUI save node (else default). `limits.max_request_bytes` caps the input; `max_calls_per_window`+`window_seconds` rate-limit. Non-`tts` routes, disallowed voices, and (voice disabled → 503) are rejected. The audit event is content-free (`audio_bytes`, `format`, `voice`, `seed` — never the input text) |
| GET | `/api/gateway/connections` | list safe Connection Control route rows for Settings; never returns token hashes or plaintext tokens |
| POST | `/api/gateway/connections` | create a gateway route `{name, api_style, model_alias, route_type, route_config, limits?, enabled?}` and return `{connection, token}`; the plaintext token is shown once. `route_type` is `chat`, `council`, `group`, `workflow`, `agent`, or `tts` (a `tts` route serves `/v1/audio/speech`) |
| PUT | `/api/gateway/connections/{connection_id}` | update safe route fields such as name, enabled, API style, alias, route type, route config, or limits |
| POST | `/api/gateway/connections/{connection_id}/rotate-token` | rotate a gateway route token and return `{connection, token}` once |
| DELETE | `/api/gateway/connections/{connection_id}` | delete a gateway route |
| GET | `/api/gateway/events` | recent redacted gateway call events, optionally filtered by `connection_id`; events omit prompt bodies and tokens |
| POST | `/api/gateway/connections/{connection_id}/test` | Settings-side local route test `{prompt}` → `{response, usage, sources, grounding_verifier?, event}` and records the same redacted gateway event shape |
| GET | `/api/embed/chats` | list safe embedded website chat rows for Settings; never returns public-key hashes or plaintext keys |
| POST | `/api/embed/chats` | create a route-bound website widget `{name, connection_id, allowed_origins?, widget_config?, limits?, enabled?}` and return `{chat, key}`; the `embed_...` public key is shown once |
| PUT | `/api/embed/chats/{chat_id}` | update safe widget fields such as name, enabled, bound gateway route, allowed origins, widget config, or limits |
| POST | `/api/embed/chats/{chat_id}/rotate-key` | rotate an embedded-chat public key and return `{chat, key}` once |
| DELETE | `/api/embed/chats/{chat_id}` | delete an embedded website chat |
| GET | `/api/embed/chats/{chat_id}/transcripts` | Settings-side retained widget transcript list, when transcript retention is enabled for that widget: query `limit`, response `{transcripts,count}`. Rows are bounded/redacted and include status, origin/session id, user/assistant/error text, sources, usage, and created time |
| DELETE | `/api/embed/chats/{chat_id}/transcripts` | delete retained transcript rows for one embedded website chat and return `{deleted}` |
| POST | `/api/embed/chat` | public widget chat endpoint: `{key, messages:[{role,content}], parent_origin?, session_id?}` authenticates the `embed_...` key, checks the widget origin allowlist, enforces widget limits (`max_messages`, `max_request_bytes`, `max_prompt_chars`, `max_calls_per_minute` per widget/IP/session), prepends server-stored `widget_config.directive` when present, runs only the bound Connection Control route, and returns `{response, usage, sources, grounding_verifier?, event}`. Browser callers cannot choose another model/route, alter route grounding flags, or set the directive |
| GET | `/embed/widget.js` | embeddable customer-site loader script. Reads `data-aidir-key`, optional `data-title`, `data-welcome`, `data-position`, `data-button-label`, and `data-accent-color`, then opens an isolated iframe chat |
| GET | `/embed/frame` | isolated iframe chat UI used by `widget.js`; posts to `/api/embed/chat` and renders returned sources as a deduplicated, collapsed "Sources used" disclosure |
| GET | `/api/patterns` | registered interaction patterns |
| POST | `/api/context/preflight` | prompt-budget preview for CLI/UI controls: `{messages, model_id, compact_now?, compact_model?, allow_paid_compaction?, memory_turns?}` → `{report}` with model window, input estimate, trim/compact flags, and warnings; does not call the answer model |
| POST | `/api/context/compact` | stateless manual compaction for CLI/UI controls: same body as preflight → `{messages, report}` where older turns may be summarized into a system message before the newest turns |
| GET | `/api/tools` | registered tools (builtin + discovered MCP): `name, description, mutates, source (builtin\|mcp), server` — for the agent-run tool picker |
| POST | `/api/research/co-storm` | create a Co-STORM-style scaffold through the registered `co_storm_scaffold` tool: `{model_id, question, sources?, perspective_count?}` → `{result:{model_id,question,perspective_count,source_count,scaffold}}` |
| GET | `/api/agent/roles` | installed delegated/team personas: `{roles:[{name,description,tools,model,source}], errors, roles_dir}`; `errors` reports malformed local markdown roles that were skipped |
| GET | `/api/agent/roles/catalog` | reviewed starter personas the user can install into `AIDIR_AGENT_ROLES_DIR`, each with category, tools, source/license metadata, and `installed` |
| POST | `/api/agent/roles/install` | `{key}` copies a reviewed catalog role into `AIDIR_AGENT_ROLES_DIR`, reloads roles, and returns the installed roles response |
| GET | `/api/agent/skills` | installed SKILL.md instruction packs: `{skills:[{name,description,allowed_tools,arguments,source}], errors, skills_dir}`; `errors` reports malformed local skills that were skipped |
| POST | `/api/agent/skills/reload` | reloads local SKILL.md files from `AIDIR_SKILLS_DIR` and returns the installed skills response |
| GET | `/api/agent/skills/catalog` | reviewed starter skills the user can install into `AIDIR_SKILLS_DIR`, each with category, allowed tools, arguments, source/license metadata, and `installed` |
| POST | `/api/agent/skills/install` | `{key}` copies a reviewed catalog skill into `AIDIR_SKILLS_DIR`, reloads skills, and returns the installed skills response |
| POST | `/api/agent/imports/preview` | `{kind:"role"\|"skill", url}` fetches one GitHub/raw markdown file into quarantine, parses it, and returns review metadata: candidate `id`, provenance, tools/arguments/model, warnings, existing source, and unified diff when replacing an installed item |
| POST | `/api/agent/imports/install` | `{kind, candidate_id}` installs a previously previewed quarantined candidate into `AIDIR_AGENT_ROLES_DIR` or `AIDIR_SKILLS_DIR`, reloads the matching registry, and returns the installed roles/skills response |
| GET | `/api/mcp/servers` | configured MCP servers with effective `enabled`, last `connected` status, `tool_count`, and `error` |
| PUT | `/api/mcp/servers/{name}` | `{enabled}` persists a per-server enabled override, resyncs MCP tools, returns that server row; 404 when not configured |
| POST | `/api/mcp/refresh` | rediscover enabled MCP servers, rebuild registered MCP tools, returns `{servers,total_tools}` |
| GET | `/api/mcp/scan` | run the local MCP config safety scanner without starting servers → `{ok,server_count,error_count,warning_count,servers:[{name,enabled,command,args_count,catalog_reviewed,status,issues,warnings}]}`; `ok` tracks blocking scan errors only, while warnings explain residual host-execution/package/env trust risks |
| GET | `/api/mcp/catalog` | curated "recommended" MCP servers for one-click add, each with `installed` state |
| POST | `/api/mcp/install` | `{key, env?, trust_confirmed:true}` adds a catalog server to the config as disabled (400 without explicit trust confirmation or required env value, 409 if already configured), resyncs without starting the disabled server → `{servers,total_tools}` |
| DELETE | `/api/mcp/servers/{name}` | remove a server from the MCP config, resync → `{servers,total_tools}` |
| GET | `/api/settings` | view settings, provider key status, and response profile |
| PUT | `/api/settings` | set the Ollama host, `response_profile`, and the runtime RAG models `rag_embed_model`/`rag_rerank_model`/`rag_context_model` ('' clears back to env defaults; GET returns the effective values) (`balanced` default, `concise` adds a short style instruction to chat + `/api/complete`; a per-conversation `system_prompt` REPLACES the profile for that conversation) |
| PUT | `/api/settings/provider-keys/{provider}` | save an encrypted cloud-provider API key |
| DELETE | `/api/settings/provider-keys/{provider}` | remove an encrypted cloud-provider API key |
| POST | `/api/settings/provider-profiles` | `{profile}` install a validated declarative OpenAI-compatible provider profile JSON; rejected if schema/version/id/base URL/auth/model rows are unsafe or invalid |
| DELETE | `/api/settings/provider-profiles/{provider}` | remove a custom provider profile and its encrypted key |
| GET | `/api/settings/node-serving` | safe serving-node share status for Settings: configured flag, token source, node identity, current base URL, LAN URL candidates, and serving warnings; never returns the token |
| POST | `/api/settings/node-serving/token` | generate/rotate a Settings-managed serving token, encrypted in SQLite; returns the plaintext token only once for copying |
| DELETE | `/api/settings/node-serving/token` | remove the Settings-managed serving token; rejected when `AIDIR_NODE_TOKEN` env override is active |
| GET | `/api/remote-nodes` | list configured trusted AI Directive nodes with timeout/request-limit policy and last check metadata; token ciphertext is never returned |
| GET | `/api/remote-nodes/events` | recent safe remote-node audit events (`check`, controller `completion`, node-side `serve_complete`) without prompt bodies or tokens |
| POST | `/api/remote-nodes` | `{name, base_url, token, slug?, enabled?, timeout_seconds?, max_request_bytes?}` validates URL/slug/policy, encrypts token, and stores a controller-side node definition |
| PUT | `/api/remote-nodes/{node_id}` | update name, slug, base URL, token, enabled flag, timeout, or request-size limit; token updates are encrypted |
| DELETE | `/api/remote-nodes/{node_id}` | delete a configured remote node |
| POST | `/api/remote-nodes/{node_id}/check` | probe a configured node's `/api/node/health` + `/api/node/models`, persist `last_status` / `last_error` / latency / model count, add an audit event, and return `{ok,node,check?}` or `{ok:false,node,error}` |
| GET | `/api/rag/documents` | list ingested RAG docs with chunk counts, assigned `tags`, and `embedding_scheme` (ingestion observability); top-level `stale_documents` counts docs whose vectors don't match the current embedding model/prefix scheme |
| POST | `/api/rag/reindex` | re-embed every document with the current embedding model + task prefixes → `{documents,reindexed,scheme}`; run after switching `AIDIR_RAG_EMBED_MODEL` (stale docs rank lexical-only until reindexed); 503 if the embed model isn't installed |
| GET | `/api/rag/tags` | list normalized Knowledge tags with document counts |
| POST | `/api/rag/documents` | ingest from `{text}` or `{url}` plus optional `tags:string[]`, `converter:"built-in"\|"markitdown"`, and contextual-retrieval opt-in `contextualize`/`context_model` (400 when requested without a model configured; response adds `contextualized` count) for URL ingestion (URL is always fetched through the SSRF-safe built-in fetch before optional MarkItDown MCP conversion; unavailable/failing MarkItDown falls back with `conversion_warning`) → `{id,title,chunks,dims,tags,converter?}`; blank pasted-text titles fall back to the first non-empty line; 503 if the embed model isn't installed |
| POST | `/api/rag/files` | multipart `{file,title?,tags?,converter?,contextualize?,context_model?}` upload into persistent Knowledge; `tags` is a comma-separated form field and `converter` is `built-in` default or `markitdown` to prefer the enabled MarkItDown MCP converter for uploaded files. Supports the same text-like/PDF/DOCX/XLSX extraction path as chat attachments as fallback, titles default to the filename stem, and unsupported/empty/oversized files fail before embedding |
| POST | `/api/rag/search` | `{query, k?, tags?, rerank_model?}` → `{results:[{chunk_id,doc_id,title,source,source_label,citation,ordinal,text,score,vector_score,lexical_score,rerank_score,match_reasons}]}` (citation-ready hybrid rank with diversity reranking and exact title/file/text match reasons); `tags` restricts retrieval to matching Knowledge documents |
| PUT | `/api/rag/documents/{doc_id}/tags` | replace a document's tags with `{tags:string[]}` and return the normalized list |
| DELETE | `/api/rag/documents/{doc_id}` | remove a doc + its chunks |
| GET | `/api/memory/notes` | list indexed Second Mind Markdown notes; query params `scope`, `project_path`, and comma-separated `tags` |
| POST | `/api/memory/notes` | create a file-backed memory note `{title, body, scope=app, project_path?, tags?, links?, pinned?, importance?, source?, source_ref?}` → `{note}` |
| PUT | `/api/memory/notes/{note_id}` | replace a memory note body/metadata and rewrite its Markdown file |
| DELETE | `/api/memory/notes/{note_id}` | delete a memory note file and its derived index row |
| GET | `/api/memory/notes/{note_id}/links` | inspect one memory note's explicit wikilinks/backlinks and unlinked mentions: `{note,links,backlinks,mentions}` |
| GET | `/api/memory/notes/{note_id}/usage` | recent recall audit events for a memory note: `{events:[{query,note_ids,scores,scope,project_path,created_at}]}` |
| POST | `/api/memory/search` | lexical memory search `{query, scope=app, project_path?, tags?, k?}` → `{results:[note...]}` |
| POST | `/api/memory/recall` | explicit recall for chat/agent clients; returns `{block, sources}` where note bodies are spotlighted as untrusted data |
| POST | `/api/memory/reindex` | rescan app/project memory Markdown files into SQLite |
| GET | `/api/memory/proposals` | list reviewed extraction proposals, default `status=pending` |
| POST | `/api/memory/proposals` | reviewed memory extraction. Default `{mode:"explicit", text, tags?, scope?, source?, source_ref?}` creates proposals only from explicit `remember:` / `memory:` lines. `{mode:"assisted", model_id, text, tags?, scope?, project_path?, source?, source_ref?}` uses `structured.complete_json` to propose ADD/UPDATE/DELETE/NOOP rows from completed text; secret-like values are redacted before proposal storage and no note is written until apply |
| POST | `/api/memory/proposals/{proposal_id}/apply` | apply one pending reviewed proposal: add writes a new note, update rewrites the referenced note, delete removes the referenced note, noop only marks the proposal applied |
| POST | `/api/memory/proposals/{proposal_id}/reject` | reject a pending memory proposal |

When grounding is enabled and the conversation has prior turns, the retrieval
query is first rewritten into a standalone question from recent history (one
temperature-0 model call, fail-open; disable with `AIDIR_RAG_QUERY_REWRITE=0`).
`POST /api/chat` also accepts `use_web` / `use_docs` / `doc_tags` /
`use_memory` / `memory_tags` / `memory_scope` / `memory_project_path` / `fetch_urls`
(single + council + group):
the backend retrieves context for the question, prepends a cited block to the
model's input, emits a `status {phase:"sources", sources:[…]}` SSE event before
tokens, and stores the sources in the assistant message `meta` (so they reload).
When `use_docs:true` and `doc_tags` is non-empty, document retrieval is limited
to those normalized Knowledge tags. When `use_memory:true`, Second Mind notes are
recalled explicitly, note text is wrapped as untrusted data, sources use
`kind:"memory"`, and memory citations are labelled `[M1]`, `[M2]`, etc.
`fetch_urls` retrieves exact public http(s)
URLs through the SSRF-safe web fetcher and adds them as cited web sources. When
`use_web:true` or `fetch_urls` has no usable web source, the stream emits the
source/error status and an `error` event, then stops before model generation.

## Compatibility notes

Connection Control gateway routes are provider-compatible adapters, not full
provider clones. OpenAI-compatible clients should set base URL
`http://localhost:8000/v1`, use `Authorization: Bearer <gateway-token>`, and
request the configured `model_alias`. Anthropic-compatible clients should set
base URL `http://localhost:8000`, send `x-api-key: <gateway-token>`, and call
`/v1/messages` with the same alias. `/v1/messages/count_tokens` is also
available for Claude Code-style preflight checks. Supported fields are intentionally narrow:
messages, model/alias, `stream`, `temperature`, and `max_tokens` on the OpenAI
path; Anthropic accepts `system`, `messages`, `model`, `stream`, and
`max_tokens`. The gateway rejects alias mismatches, disabled routes, unsupported
route types, unknown/unsafe request fields, and limit violations instead of
silently ignoring them.

Real-usecase smoke checklist:

- `aidir gateway snippet <id>` prints the active base URLs and curl shapes.
- `aidir gateway claude-code <id> --token <gateway-token>` prints Claude Code /
  Free Claude Code environment exports for the route.
- `aidir gateway test <id> "hello"` exercises the configured internal route.
- Python OpenAI SDK clients use `base_url="http://localhost:8000/v1"` and
  `api_key="<gateway-token>"`.
- Anthropic SDK clients use `base_url="http://localhost:8000"` and
  `api_key="<gateway-token>"`.
- Cursor-like or other OpenAI-compatible clients should be pointed at the
  exposed alias, not an internal provider id.

## Model library ("Add AI" page)
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/library` | the editable list + install state + fit verdict |
| POST | `/api/library/add` | add a model to the editable list without downloading |
| POST | `/api/library/forget` | remove a model from the editable list |
| GET | `/api/library/search` | scrape ollama.com/library by `q` query |
| GET | `/api/library/popular` | scrape popular ollama.com/library entries |
| GET | `/api/models/hf/search` | Hugging Face GGUF repository discovery |
| GET | `/api/models/hf/files` | list GGUF files for one Hugging Face repo |
| POST | `/api/models/pull` | **SSE** Ollama pull progress |
| POST | `/api/models/remove` | uninstall weights |
| POST | `/api/models/import` | **SSE** import a local `.gguf` (+ optional mmproj) |
| POST | `/api/models/download` | **SSE** download GGUF(s) from URL then import |
| GET | `/api/models/loaded` | models resident in memory (Ollama `/api/ps`): name, size_gb, size_vram_gb, placement (gpu/cpu/partial), expires_at |
| POST | `/api/models/load` | `{name, keep_alive?}` warm a model into memory (no generation); keep_alive `-1`=resident, e.g. `"30m"` |
| POST | `/api/models/unload` | `{name}` evict a model from memory now |

## Filesystem picker
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/fs/roots` | browsable roots (`config.browse_roots`) |
| GET | `/api/fs/list` | list a dir by query params `path`, `dirs_only`, and optional `ext` (confined to roots) |

## Chat
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/conversations` | list conversations, optionally filtered by `kind` query |
| POST | `/api/conversations` | create a conversation |
| GET | `/api/conversations/search` | full-text search across message content: `?q=&kind?=&limit?=` → `{results:[{conversation_id,title,kind,created_at,message_id,snippet,rank}]}` (FTS5 BM25, one row per conversation, `[match]`-marked snippet) |
| GET | `/api/conversations/{cid}` | fetch a conversation with messages |
| PUT | `/api/conversations/{cid}` | set/clear per-conversation behavior `{system_prompt?, temperature?}` (temperature 0–2; empty/null clears; the system prompt prepends to every turn AND replaces the global `response_profile` for this conversation — small models drop personas when both are present; temperature applies to single-chat model calls) |
| DELETE | `/api/conversations/{cid}` | delete a conversation |
| POST | `/api/chat/attachments` | multipart file upload for chat attachments; returns `{attachment:{id,name,size,type,kind}}` |
| GET | `/api/chat/attachments/{aid}/content` | serve one uploaded attachment by id, path-confined, for reloadable previews |
| POST | `/api/chat` | **SSE** a model reply via a pattern; `400` when `content` is empty/whitespace with no attachments; `regenerate:true` retries the latest answer in place (trailing assistant message deleted and rewritten, no new user row; `content` = the last user turn; 400 for group chat or an empty conversation); `edit_last:true` is regenerate plus an in-place UPDATE of the last user row's content to `content` first (`messages_fts` follows the edit; v1 edits text only — attachment meta on the edited turn is cleared and `attachments` in the body is a 400; same group-chat/empty-conversation 400s as regenerate); after the first exchange a fire-and-forget model call replaces the first-message placeholder title (`AIDIR_AUTO_TITLES=0` disables; manual/changed titles are never clobbered); writes the user message plus a pending assistant row, then updates that row with the final answer/error even if the SSE client disconnects |
| POST | `/api/complete` | stateless completion for the CLI and Compare page: `{messages, model_id, pattern_id, members?, judge?, participants?, use_web?, use_docs?, use_memory?, doc_tags?, memory_tags?, memory_scope?, memory_project_path?, fetch_urls?, compact_now?, compact_model?, allow_paid_compaction?}` (council/debate use members+judge and optional `member_roles` — a seat-index→installed-role-name map giving each member that persona's system prompt (400 for unknown roles/seats; persisted as `memberRoles` in council meta); group_chat uses participants; grounding/memory flags emit the same `sources` status frame and web-failure abort behavior as `/api/chat`; every run emits `status {phase:"context_budget"}` before model tokens; on client disconnect the pattern stream is closed immediately — nothing is persisted, and council/group member tasks are cancelled) |

`/api/chat` body: `{conversation_id, model_id, content, pattern_id, members?,
judge?, member_roles?, participants?, attachments?, use_web?, use_docs?, use_memory?,
doc_tags?, memory_tags?, memory_scope?, memory_project_path?, fetch_urls?,
memory_mode?, memory_turns?, compact_now?, compact_model?,
allow_paid_compaction?, tool_calling?, tool_mode?, tool_calling_max_steps?,
mcp_tools?, regenerate?, edit_last?}` where
`attachments` is a list of uploaded attachment ids from
`/api/chat/attachments`. `memory_mode` is `auto` (default rolling summary),
`last_n` (only the last `memory_turns` stored messages), or `off` (current turn
only); `memory_turns` is clamped from 1-200 and defaults to 24. `compact_now`
forces an explicit compaction pass before the next model call, and
`compact_model` can override the summarizer model; paid compacting models are
blocked unless `allow_paid_compaction` is true. Text-like
attachments, PDFs, DOCX, and XLSX files are extracted into the current user
turn; image attachments are sent as multimodal image parts to models/providers
that support them. `tool_calling:true` is single-chat only; `tool_mode` must be
`read_only` (the default) and any other planned mode fails closed. It routes the
turn through the agent pattern with a bounded step cap (`tool_calling_max_steps`,
clamped server-side) and read-only tools from the enabled Chat Tools switches:
web search/fetch when `use_web` is on,
`rag_search` when `use_docs` is on, `memory_search` when `use_memory` is on, and
registered read-only MCP tools. `mcp_tools` optionally narrows that last set to
a specific list of MCP tool names: omitted/`None` keeps all registered
read-only MCP tools (default), `[]` disables MCP tools for the turn, and an
explicit list is intersected against the registry so it can only narrow, never
widen (mutating or unregistered names are simply dropped). Chat tool calling
uses optional tool policy: the model may answer directly with `finish` when a
tool is not useful, so the toggle grants access rather than forcing a call.
Mutating tools are not available in this chat slice, and image attachments are
rejected for agentic chat until multimodal tool planning is designed.

The event stream carries `{type, source, text, data}` per `StreamEvent`; before
tokens it emits `status {phase:"context_budget", ...}` with the final prompt
budget report. Agentic chat also emits `status {phase:"tool_calls",
tool_calls:[{id,step,tool,status,input?,output?,error?}]}` snapshots as the
agent acts and observes. After a completed turn it emits
`status {phase:"usage", usage:{input_tokens_est,
output_tokens_est,total_tokens_est,input_tokens?,output_tokens?,total_tokens?,
duration_ms,sources,estimated,usage_source}}`. Exact token fields are present
when LiteLLM/provider stream usage is available; estimate fields remain the
fallback for local Ollama, remote nodes, and providers that omit usage. Chat
persists the same usage object, and agentic chat persists `tool_calls`, in
assistant message metadata.

## Workflows
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/workflows` | list workflows |
| POST | `/api/workflows` | create a workflow |
| GET | `/api/workflows/templates` | curated read-only starter workflows (id, name, description, full steps) |
| POST | `/api/workflows/templates/{template_id}/install` | copy a template into a normal editable workflow; `__AUTO_MODEL__` resolves to the first available local chat model (400 when no chat model exists, 404 unknown id) |
| POST | `/api/workflows/plan` | `{goal, model_id}` → a model-drafted, validated `{name, steps}` draft (not saved/run); planner prefers top-level `input_schema`/`output_schema` per step and normalizes misplaced schema fields out of `config` |
| GET | `/api/workflows/safety` | workflow code execution posture: `{sandbox_code_step_enabled, sandbox_available, code_steps_sandboxed, generated_code_requires_approval}` |
| GET | `/api/workflows/{wid}` | fetch one workflow |
| PUT | `/api/workflows/{wid}` | save one workflow; step rows may include top-level `input_schema` metadata and enforced `output_schema` |
| DELETE | `/api/workflows/{wid}` | delete one workflow |
| POST | `/api/workflows/{wid}/run` | optional `{allow_host_generated_code:false, allow_mutating_tools:false}`; start a background run, returns the run record. AI-planned code steps are blocked from host fallback unless this flag is true or the Docker workflow-code sandbox is active. Workflow `tool` steps whose registry entry has `mutates:true` are rejected unless `allow_mutating_tools` is true; scheduled runs only allow saved mutating steps with `config.trust_mutation:true`. Model-bearing steps include estimated `usage`, and the returned/polled run includes a run-level usage rollup when any step has usage |
| GET | `/api/workflows/{wid}/runs` | run history, including run-level `usage` when available |
| GET | `/api/runs/{run_id}` | poll a run; response includes `log[].usage` for model-bearing steps and a run-level `usage` rollup |
| DELETE | `/api/runs/{run_id}` | delete a run |
| POST | `/api/runs/{run_id}/cancel` | cancel an in-flight run; workflow code subprocesses and sandboxed `run_command` containers are terminated best-effort |
| GET | `/api/schemas` | list reusable schemas |
| POST | `/api/schemas` | create a reusable schema |
| DELETE | `/api/schemas/{sid}` | delete a reusable schema |

## Agent (Phase 4)
| Method | Path | Purpose |
|---|---|---|
| POST | `/api/agent/run` | start a background agent session, returns the record |
| GET | `/api/agent/sessions` | session history, including estimated run-level `usage` when available |
| GET | `/api/agent/{sid}` | poll one session (status + steps + answer); steps include estimated decision-call `usage`, and the session includes a rollup. Failed step-limit/loop-guard runs may still include a partial `answer` explaining the last action/observation |
| DELETE | `/api/agent/{sid}` | delete an agent session |
| GET | `/api/agent/{sid}/files` | files the agent produced in its workspace |
| GET | `/api/agent/{sid}/file` | serve one workspace file (e.g. a chart PNG) by `path` query, path-confined |
| POST | `/api/agent/{sid}/approve` | `{approved}` — resume an approve-mode pause |
| POST | `/api/agent/{sid}/cancel` | cancel an agent session; sandboxed `run_command` containers are terminated best-effort |

`/api/agent/run` body: `{goal, model_id, mode=auto|approve, tools?, max_steps=12,
workspace=false, team=false, data_files?, use_memory?, memory_tags?,
memory_scope?}`. With `workspace:true` the agent gets
a sandboxed folder plus `write_file`/`run_command`; otherwise read-only tools.
When `use_memory:true`, explicit Second Mind recall is prepended to the agent
goal as spotlighted untrusted context.
Both default sets include `delegate` (spawn a role sub-agent). `team:true` runs
the role pipeline (planner→coder→reviewer→tester) instead of a single agent.
`data_files` (host paths under the browse roots) are validated before a session
row is created, then copied into the workspace before the run and prime the
agent with the `data_analyst` role (pandas analysis + charts). `team` or
`data_files` both force a workspace. See docs/backend/agent.md.

## Voice (text-to-speech)
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/tts/status` | is voice usable: `{enabled, reachable, backend, base, node_installed, voices:[{id,label,kind}]}` (voices read live from ComfyUI's `/object_info`, else config presets) |
| GET | `/api/tts/voices` | selectable voices `{voices:[{id,label,kind,...}]}` — node presets (`preset:<speaker>`) + saved designed/cloned voices; `[]` when voice is disabled |
| POST | `/api/tts/voices` | save a designed voice `{name, instruct, seed?}` → the voice `{id:"designed:<n>",label,kind,instruct,seed,sensitive}`. 404 when disabled, 400 on missing name/description |
| POST | `/api/tts/voices/clone` | **multipart** clone a voice: `audio` file + `name`, `ref_text`, `consent` (must be true), `seed?` → `{id:"cloned:<n>",…,sensitive:true}`. Reference audio is stored first-party and never exported. 400 without consent / name / audio, or when the clip exceeds the size cap |
| DELETE | `/api/tts/voices/{voice_id}` | delete a saved `designed:`/`cloned:` voice (presets are not deletable; a cloned voice's reference audio is removed too) → `{ok}` |
| POST | `/api/tts` | start a background synthesis; body `{text, voice?, seed?}` where `voice` is a voice id (`preset:<speaker>` \| `designed:<id>` \| `cloned:<id>`, defaults to first preset) → the pending job record. 404 when voice is disabled |
| GET | `/api/tts/jobs/{jid}` | poll one job: `{id, status:pending\|running\|done\|error, voice, seed, error, audio_url}` |
| GET | `/api/tts/audio/{jid}` | stream a finished job's audio file (MIME follows the produced extension) |
| GET | `/api/tts/models` | Qwen3-TTS model catalog + install status: `{available, root, models:[{repo,label,size_gb,feature,required?,installed,size_bytes,downloading}]}`. `available:false` when ComfyUI's models dir isn't locally reachable |
| POST | `/api/tts/models/download` | start a background snapshot download `{repo}` → `{id,repo,status,error,downloaded_bytes}`; poll the job. 400 for unknown repo or when management is unavailable |
| GET | `/api/tts/models/download/{jid}` | poll a download job (`downloaded_bytes` grows live) |
| DELETE | `/api/tts/models/{name}` | remove an installed model folder (repo id or dir name) → `{ok}` |

Voice is a **separate modality** from chat — a TTS model returns audio, not
tokens — so it lives off the SSE token contract in its own subsystem
(`app/tts.py`), dispatching to a swappable backend (`comfyui` now; `dashscope`
reserved). OFF by default (`AIDIR_VOICE_ENABLED=1` to opt in); synthesis runs on
a local ComfyUI + ComfyUI-Qwen-TTS sidecar. Audio is ephemeral (a bounded
in-memory job registry; files under a scratch dir). `seed` is echoed as the
effective seed for reproducibility, applied only when the node exposes one.
Cloned voices (a later phase) are first-party only and never exported here. See
docs/backend/tts.md.
