<!-- AI-DOC
covers: backend/app/tts.py, backend/app/voice_models.py, backend/app/tts_workflows/*.json
directive: If you change the TTS seam, a backend, the job lifecycle, the voice
           model, or a workflow template, update THIS doc in the same change and
           bump last-verified. The ComfyUI HTTP client lives in providers.md;
           the endpoints live in API.md.
last-verified: 2026-07-09
-->

# Voice (text-to-speech)

Voice is a **separate modality** from chat. A TTS model returns a *waveform*,
not tokens, so it does not fit the `Pattern` → `StreamEvent(token)` → SSE
contract. Instead it lives in its own small subsystem (`app/tts.py`) reached by
dedicated endpoints (see [API.md](../API.md) → *Voice*). OFF by default
(`AIDIR_VOICE_ENABLED=1` to opt in), so local-first stays zero-config and no GPU
is touched unless asked.

## The swappable seam
`synthesize(text, voice, seed) -> (bytes, ext, effective_seed)` dispatches on
`config.VOICE_BACKEND`:

- **`comfyui`** — a local ComfyUI + ComfyUI-Qwen-TTS sidecar running the
  open-weights Qwen3-TTS models. Private, GPU, the default and only wired backend.
- **`dashscope`** — a reserved slot for Alibaba's hosted `qwen3-tts-flash` via
  the LiteLLM speech API. The seam is shaped for it; it raises "not implemented".

Because the seam is the only thing the API/UI know about, swapping or adding a
runtime never changes the contract.

## Background job lifecycle
Synthesis takes seconds (and, on the very first call, a Hugging Face model
download), so a request does not block:

1. `start_job(text, voice, seed)` registers a job and launches an `asyncio`
   task, returning the `pending` record. The UI polls `GET /api/tts/jobs/{id}`.
2. The task runs `synthesize`, writes the audio under `VOICE_OUTPUT_DIR`, and
   flips the job to `done` (with `audio_url`) or `error`.
3. `GET /api/tts/audio/{id}` streams the file; MIME follows the extension.

Audio is **ephemeral**: the job registry is bounded in-memory (`_JOB_LIMIT`,
oldest finished pruned, files unlinked) and the audio is never persisted. Saved
*voices* (designed **and** cloned) persist in the `tts_voices` table — only the
reusable voice definition (a description, or a reference clip under
`VOICE_ASSETS_DIR`), never the produced audio.

## ComfyUI workflow templates
`tts_workflows/*.json` are ComfyUI **api-format** graphs with sentinel strings
(`__TEXT__`, `__SPEAKER__`, `__MODEL__`). `_graph()` loads a template,
substitutes by **value** (not string interpolation, so quotes/newlines in the
text can't corrupt the JSON), and drops `_`-prefixed comment keys before
queueing. Templates: `custom_voice.json` (preset "read-aloud"),
`voice_design.json` (described voice, 1.7B), and `voice_clone.json` (`LoadAudio`
→ clone → save). Each node's `class_type` is the node's **registered ComfyUI
key** — `FB_Qwen3TTSCustomVoice` / `FB_Qwen3TTSVoiceDesign` /
`FB_Qwen3TTSVoiceClone` (the `FB_` prefix, verified via `/object_info`, **not**
the Python class names in the README). The same `FB_*` names are the constants
`_NODE_CUSTOM/_NODE_DESIGN/_NODE_CLONE` used for node introspection (speakers,
seed detection). `_resolve_voice` picks the template + node from the voice id;
`__SAVE_NODE__` is filled from
`VOICE_SAVE_NODE`. Each template carries **all** of the node's required inputs
(`model_choice`/`device`/`precision`/`language`) — ComfyUI rejects a prompt that
omits any. If an installed node exposes different names, adjust the template to
match `/object_info`; the code substitutes by value, not position.

## Voice ids and the voice bank
A `voice` is addressed by a prefixed **id**, resolved by `_resolve_voice`:
- `preset:<speaker>` — a node speaker (a bare name is also accepted for
  back-compat). Preset speakers (`available_voices`) are read **live** from the
  node's `speaker` combo via `/object_info`, falling back to
  `config.VOICE_PRESETS` only when the sidecar is unreachable — so we never
  hard-code speaker names that might not match the installed model.
- `designed:<id>` — a saved described voice from the `tts_voices` bank; synthesis
  uses `voice_design.json` with the stored `instruct` (+ optional saved seed).
- `cloned:<id>` — a saved cloned voice; synthesis uploads its stored reference
  clip to ComfyUI (`comfyui.upload_audio`) and runs `voice_clone.json`
  (`LoadAudio` → `VoiceCloneNode`) with the stored transcript.

`list_voices` returns presets then saved voices; `create_designed_voice`,
`create_cloned_voice`, and `delete_voice` manage the bank (presets aren't
deletable; deleting a cloned voice also removes its reference clip).

**Cloning (consent-gated).** `create_cloned_voice(name, audio, filename,
ref_text, consent, seed)` refuses without `consent=True`, caps the clip at
`VOICE_MAX_REF_BYTES`, stores it under `VOICE_ASSETS_DIR`, and writes a
`kind='cloned'`, `sensitive=1` row (`instruct` = the transcript). The reference
audio path is **never** included in any API response — `_public_voice` omits
`asset_path` — so the biometric artifact stays first-party.

**`seed`** is feature-detected: applied only when the node exposes a `seed`
input, and the *effective* seed is echoed in the job for reproducibility
(best-effort — neural TTS on GPU is not guaranteed bit-exact). A designed voice
can carry its own saved seed; an explicit request seed overrides it. Together
`voice`+`seed` are the reproducible handle.

## Running the sidecar (setup)
Voice needs a ComfyUI process with the Qwen-TTS node. This is a heavy, GPU,
self-contained environment and **must stay in its own venv/container** — it pins
`transformers==4.57.3` (incompatible with ≥5.0), which must never leak into the
backend's `uv` env. Point the app at it with `AIDIR_COMFYUI_BASE`
(default `http://localhost:8188`) or the UI `comfyui_base` setting.

**One-shot setup:** `scripts/setup-comfyui-tts.sh` clones ComfyUI into an
isolated venv, installs the node, and downloads the models. Otherwise, by hand:

1. Install ComfyUI (github.com/comfyanonymous/ComfyUI) and run it on `:8188`.
2. Install the `ComfyUI-Qwen-TTS` custom node (github.com/flybirdxx/ComfyUI-Qwen-TTS).
   Do **not** just `pip install -r` its requirements — on Apple Silicon that pulls
   `onnxruntime-openvino` (Intel-only; the node imports plain `onnxruntime`) and an
   unpinned `huggingface_hub`. Install explicitly: `transformers==4.57.3` +
   `huggingface_hub>=0.34,<1.0` (transformers needs <1.0 — a stray `hf_hub` 1.x
   upgrade crashes ComfyUI at import) + `librosa soundfile accelerate numpy scipy
   safetensors einops tiktoken sentencepiece sox onnxruntime`, plus the **SoX
   binary** (`brew install sox`, needed by pysox). Skip sageattention/flash-attn
   (CUDA-only; falls back to sdpa) and launch with `PYTORCH_ENABLE_MPS_FALLBACK=1`.
3. **Download the models with the node's own downloader** —
   `python download_models.py` (in the node dir; `--small` for 0.6B, `--all` for
   every repo). It writes to `ComfyUI/models/qwen-tts/Qwen/…`. Node → repo map
   (`nodes.py` `HF_MODEL_MAP`): **Base** → `*-Base`, **VoiceDesign** →
   `1.7B-VoiceDesign`, **CustomVoice** → `*-CustomVoice` (dedicated weights — our
   read-aloud `CustomVoiceNode` needs these, *not* the Base repo). Tokenizer
   always. ~8 GB VRAM per model; the templates set `unload_model_after_generate`
   so it shares GPU/RAM with Ollama.

A bundled, opt-in Docker image for the sidecar is a follow-up; today the app
talks to a ComfyUI you run.

## TTS gateway (`/v1/audio/speech`)
A Connection Control route with `route_type: "tts"` maps a token + alias to voice
synthesis, served OpenAI-style at `POST /v1/audio/speech` (`main.openai_audio_speech`).
`route_config` gates voices: a `voices` allow-list, a `default_voice`, and
`allow_cloned` — `_gateway_tts_voice` refuses a `cloned:` voice unless
`allow_cloned` is true, and with no allow-list permits only `preset:` voices.
`response_format` `mp3`/`flac` picks the ComfyUI save node (passed as
`synthesize(..., save_node=)`). `limits.max_request_bytes` caps the input;
`max_calls_per_window` rate-limits. The audit event is **content-free** — byte
count, format, voice id, seed; never the input text. See [API.md](../API.md).

## Voice model management (`voice_models.py`)
Download/remove the Qwen3-TTS models the sidecar loads, from the app —
`GET/POST/DELETE /api/tts/models*` (see [API.md](../API.md)). Works only when the
backend can reach ComfyUI's `models` dir on the **local** filesystem
(`config.COMFYUI_MODELS_DIR`, else `~/ComfyUI/models`); `available()` is False
otherwise (ComfyUI remote → manage there; the node also auto-downloads on first
use). `CATALOG` is the Qwen3-TTS family (repo id, label, size, feature);
`list_models()` adds `installed` (dir has real files, no `.incomplete`) +
`size_bytes`. `start_download()` runs `huggingface_hub.snapshot_download` into
`<models>/qwen-tts/<repo-name>` off the event loop as a polled background job;
auth is ambient (`HF_TOKEN` / `hf auth login` — authenticated pulls avoid the
unauthenticated rate-limit stalls). `remove()` deletes a model's folder.

## Roadmap (Phases 0–4 done)
| Phase | Adds |
|---|---|
| 0 — read-aloud | preset voices, ComfyUI backend, swappable seam, forward-compatible `voice`+`seed` contract |
| 1 — voice bank | `tts_voices` table → addressable ids (`preset:`/`designed:`); **voice design** (seed shipped in Phase 0) |
| 2 — cloning | reference-audio upload (consent-gated), `voice_clone.json`; cloned voices flagged **sensitive**, reference audio never exported |
| **3 — model management** *(done)* | in-app download/remove catalog for the Qwen3-TTS variants (`voice_models.py`, local ComfyUI only) |
| **4 — TTS gateway** *(done)* | `tts` gateway route + OpenAI-style `/v1/audio/speech`; per-route voice allow-list (`voices`/`default_voice`/`allow_cloned`), rate/size limits, content-free audit |

**Safety stance:** cloned voices are derived from a real person's voice — they
are first-party only. **Enforced:** creation requires an explicit `consent` flag,
the row is flagged `sensitive`, and the reference audio (`asset_path`) is never
returned by any voice endpoint. The Phase-4 gateway enforces the same: a `cloned:`
voice is refused on `/v1/audio/speech` unless the route sets `allow_cloned`.
