<!-- AI-DOC
covers: backend/app/main.py, config.py, registry.py, structured.py, context.py, catalog.py
directive: If you change any of these modules' responsibilities, public
           functions, or config knobs, update the matching section here.
           (Endpoint list lives in docs/API.md; schema in docs/DATA_MODEL.md.)
last-verified: 2026-06-23
-->

# Backend core modules

## main.py — the FastAPI app
Wires everything together: defines all `/api` routes (see [API.md](../API.md)),
the Pydantic request bodies, the `_sse` helper, and the startup hook
(`init_db` + `seed_library` + `scheduler.start`). Also mounts the built
frontend in Docker/prod (the `./static` dir) so API + UI share one origin.
Background tasks for runs/agents live in module-level dicts (`_run_tasks`,
`_agent_tasks`, `_agent_pending`) keyed by id, used for cancel + approval.

> It's a single large file. If it keeps growing, the planned refactor is to
> split into routers (chat / models / workflows / agent). Until then, group new
> endpoints with their section's comment banner.

## config.py — runtime configuration
Loads `backend/.env` (real env vars win). Exposes constants and helpers:
`DB_PATH`, `DEFAULT_OLLAMA_HOST`, `OLLAMA_NUM_CTX` (8192 — set explicitly so
Ollama doesn't silently truncate), `RESPONSE_RESERVE_TOKENS`, `ALLOWED_ORIGINS`,
the **sandbox** knobs (`SANDBOX_IMAGE`, `SANDBOX_CPUS/MEMORY/PIDS/TIMEOUT`,
`SANDBOX_CODE_STEP`, `WORKSPACES_DIR`), `MODEL_DOWNLOADS_DIR`, and the functions
`browse_roots()` (file-picker allow-roots) and `cloud_api_keys()`.
`cloud_api_keys()` resolves each provider key as **env var → OS keychain → None**
(keychain via `keyring`, service `ai-directive`; set one with
`keyring set ai-directive OPENAI_API_KEY`). Keychain-sourced keys are exported to
`os.environ` so LiteLLM sees them; missing `keyring` degrades to `.env` only.

## registry.py — the model hub
The single source of truth for "what can I chat with" and how to call it.
- `list_models()` — local (from Ollama) + cloud catalog, each `{id,label,
  provider,type,available}`. Cloud entries are `available` only when their key
  is set.
- `resolve(model_id)` — maps a stable id to LiteLLM `acompletion` kwargs. Ollama
  ids (`ollama/<name>`) → `ollama_chat/<name>` + `api_base` + `num_ctx`; cloud
  ids are already valid LiteLLM strings. **Everything that calls a model goes
  through `resolve` — never build provider kwargs elsewhere.**
- `CLOUD_CATALOG` — the curated cloud model list (ids double as LiteLLM strings).

## structured.py — the reliability core
`complete_json(model_id, instruction, input_data, output_schema, max_retries=2,
images=None)`: prompts for a single JSON value, extracts it (tolerant of code
fences / surrounding prose via `_extract_json`), validates against the schema,
and on failure re-prompts with the validation error appended. Raises `ValueError`
if still invalid after retries. Also `image_to_url` / `user_content` build
multimodal (vision) messages. **Reuse this for any "model must return
well-formed X" — workflow `ai` steps and agent tool selection both depend on
it.**

## context.py — per-model history budgeting
`build(conversation_id, model_id, window=None)` returns the message list to send,
fit to the model's token window: if everything fits, send it all; otherwise keep
the newest turns verbatim and fold older ones into an incremental rolling summary
(only newly-rolled-out turns are summarized, stored via `db.set_summary`).
`context_window(model_id)` gives the effective input window (Ollama → num_ctx;
cloud → LiteLLM model info). Council budgets to its most-constrained member.

## catalog.py — curated model menu
`CATALOG`: a hand-maintained list of installable local models (name, size,
min_ram, family, tags, blurb) — Ollama has no metadata API, so this seeds the
"Add AI" page. `fit(min_ram_gb, host_ram_gb)` → ok|tight|over|unknown badge.
The list goes stale (training-cutoff); the app's live "Popular"/search
(providers/ollama_library) is the real source for newest models.
