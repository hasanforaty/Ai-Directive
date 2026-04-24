<!-- AI-DOC
covers: backend/app/providers/*.py
directive: If you add a provider or change how models are listed/pulled/imported
           /discovered, update this file in the same change.
last-verified: 2026-06-28
-->

# Providers

Adapters to the outside model world. Cloud models go through LiteLLM directly
(see `registry.py`); these modules cover local Ollama and model discovery.

## ollama.py — the local daemon
Talks to the Ollama HTTP API at `ollama_host()` (settings-overridable).
- `list_local_models()` / `installed()` — installed models + sizes; `is_reachable()`.
  Each `list_local_models` entry carries a `chat` flag; `_is_embedding_model`
  marks embedding-only encoders (family `bert`/`nomic-bert`, an `embed` in the
  name, or the configured `RAG_EMBED_MODEL`) as `chat: False` so chat selectors
  and the workflow planner skip them. RAG still embeds with them via config.
- `list_cloud_models(api_key)` — list **Ollama Cloud** models via the OpenAI-
  compatible `GET {OLLAMA_CLOUD_BASE}/v1/models` with the key. Returns entries
  `{id: "ollamacloud/<name>", provider: "ollama", type: "cloud", …}`; `[]` on no
  key or any error (never raises — must not break the model list). `registry`
  appends these when the `ollama` key is set and routes `ollamacloud/*` to
  ollama.com (see core.md → `resolve`).
- `pull(name)` — async-iterates pull progress (streamed to the UI as SSE).
- `delete(name)`, `show(name)` — uninstall / fetch metadata (used to backfill
  params/family after install).
- `loaded()` — models resident in memory via `/api/ps`: name, `size_gb`,
  `size_vram_gb`, computed `placement` (gpu/cpu/partial), `expires_at`. `[]` if down.
- `load(name, keep_alive=-1)` — warm a model with an empty-prompt
  `/api/generate` (no output); numeric `keep_alive` `-1`=resident, or e.g.
  `"30m"`. Legacy string `"-1"` is normalized before calling Ollama.
- `unload(name)` — evict now via `/api/generate` `keep_alive: 0`. (Warming removes
  load time, not weight — an over-budget model still offloads/swaps.)
- `download_models(name, urls, dest_dir)` — download GGUF(s) from URLs into a
  per-model subfolder (`dest_dir/<model>/`, so a model + its mmproj live
  together), then register them (async progress).
- `import_gguf(name, paths)` — hash a local `.gguf` (+ optional mmproj for vision)
  into an Ollama blob and `create` the model — works even with a remote Ollama.

## ollama_library.py — official library discovery
Scrapes **ollama.com/library** (BeautifulSoup, defensive) because Ollama has no
metadata API. `search(query)`, `popular()`, `fetch_model(name)` (per-model page
enrichment). Parses both first-party (`/library/<name>`) and community
(`/<user>/<model>`) entries. `infer_family` / `_caps_from_text` derive
family/capability tags. This is the real source for models newer than the
hardcoded `catalog.py`.

## huggingface.py — GGUF discovery
`search_gguf(query)` finds GGUF-bearing HF repos and ranks them by **provenance
then downloads**: each result carries `owner` + `publisher` (`'official'` for a
model author's own org, `'trusted'` for a known community quanter, else `None`),
so first-party/trusted repos sort above unknown forks. `list_gguf_files(repo)`
lists a repo's `.gguf` files with sizes, detected quant, mmproj flag, and a ready
download URL each. Feeds the "import from URL" flow (`/api/models/download`).
Surfaced via `/api/models/hf/*`. (On HF every GGUF repo is just an `owner/name`,
even the official one — the `publisher` flag is what marks it.)

## Gateway route metadata
Cloud gateways can expose the same upstream model family through different
routes with different billing, latency, and availability. Provider rows should
preserve both:
- `provider` — the route the app will call (`openrouter`, `agentrouter`,
  `anthropic`, etc.).
- `upstream_provider` — the model owner/family when known (`anthropic`,
  `openai`, `meta-llama`, etc.).

The frontend uses this to label rows such as "Anthropic via OpenRouter" versus
"Anthropic via AgentRouter" without merging the ids. Keep duplicate upstream
models as separate stable ids unless the routing/cost semantics are identical.

`agentrouter.py` also exposes `check_auth(api_key)`, a no-cost `/models`
preflight used by diagnostics. AgentRouter can return
`unauthorized_client_error` before a model call even when a token is saved; the
preflight lets the app report that as "provider rejected this client/token"
instead of a generic LiteLLM chat failure. The request sends only transparent app
identity headers and does not masquerade as another supported client.

## Adding a provider
Keep the same shape: an async module that returns plain dicts/lists; expose it
through a `main.py` endpoint; never leak provider-specific kwargs outside
`registry.resolve` (for chat) or the provider module (for management). Update
this doc.
