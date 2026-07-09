#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Set up the ComfyUI + Qwen3-TTS voice sidecar for AI Directive.
# Tuned for macOS / Apple Silicon (MPS); works on Linux/NVIDIA too (see notes).
#
# It clones ComfyUI into an ISOLATED venv (never the backend's `uv` env — the
# Qwen-TTS node pins transformers==4.57.3), installs the node, and downloads the
# models via the node's OWN downloader. Idempotent: safe to re-run.
# It does NOT start the server — it prints the launch command at the end.
#
# Run (foreground):   bash scripts/setup-comfyui-tts.sh
# Run (background):   nohup bash scripts/setup-comfyui-tts.sh > ~/comfyui-tts-setup.log 2>&1 &
#                     tail -f ~/comfyui-tts-setup.log
#
# Override via env, e.g.:  MODEL_SET="--all" COMFY_DIR="$HOME/ComfyUI" bash scripts/setup-comfyui-tts.sh
# ---------------------------------------------------------------------------
set -euo pipefail

COMFY_DIR="${COMFY_DIR:-$HOME/ComfyUI}"
PYTHON_BIN="${PYTHON_BIN:-python3.12}"
PORT="${PORT:-8188}"
# Model set passed to the node's download_models.py:
#   --small  → 0.6B (tokenizer + 0.6B-Base + 0.6B-CustomVoice + 1.7B-VoiceDesign)  [Mac default]
#   (empty)  → 1.7B (tokenizer + 1.7B-Base + 1.7B-VoiceDesign + 1.7B-CustomVoice)
#   --all    → every repo (0.6B and 1.7B)
MODEL_SET="${MODEL_SET:---small}"

log() { printf '\n\033[1;36m▶ %s\033[0m\n' "$*"; }

log "ComfyUI dir : $COMFY_DIR"
log "Python      : $PYTHON_BIN"
log "Model set   : ${MODEL_SET:-<1.7B default>}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "✖ '$PYTHON_BIN' not found. On macOS:  brew install python@3.12" >&2
  echo "  (or set PYTHON_BIN to an existing 3.11/3.12 interpreter)" >&2
  exit 1
fi

# 1) ComfyUI (the engine)
if [ ! -d "$COMFY_DIR/.git" ]; then
  log "Cloning ComfyUI"
  git clone https://github.com/comfyanonymous/ComfyUI.git "$COMFY_DIR"
else
  log "ComfyUI present — updating"
  git -C "$COMFY_DIR" pull --ff-only || true
fi
cd "$COMFY_DIR"

# 2) isolated venv
[ -d "$COMFY_DIR/venv" ] || "$PYTHON_BIN" -m venv "$COMFY_DIR/venv"
# shellcheck disable=SC1091
source "$COMFY_DIR/venv/bin/activate"
python -m pip install --upgrade pip

# 3) PyTorch (MPS wheels on macOS by default) + ComfyUI deps
log "Installing PyTorch + ComfyUI requirements"
pip install torch torchaudio
pip install -r requirements.txt

# 4) Qwen-TTS custom node + its deps
NODE_DIR="$COMFY_DIR/custom_nodes/ComfyUI-Qwen-TTS"
if [ ! -d "$NODE_DIR/.git" ]; then
  log "Cloning ComfyUI-Qwen-TTS node"
  git clone https://github.com/flybirdxx/ComfyUI-Qwen-TTS.git "$NODE_DIR"
else
  log "Qwen-TTS node present — updating"
  git -C "$NODE_DIR" pull --ff-only || true
fi
# The SoX binary is required by the node's pysox dependency (audio I/O at runtime).
if ! command -v sox >/dev/null 2>&1; then
  log "Installing the SoX binary"
  command -v brew >/dev/null 2>&1 && brew install sox || echo "⚠ install SoX yourself (brew install sox)"
fi
# Install the node's runtime deps EXPLICITLY and Mac-correctly. We do NOT
# `pip install -r requirements.txt` because it lists onnxruntime-openvino (Intel/
# OpenVINO — wrong on Apple Silicon; the node just imports plain onnxruntime) and
# an unpinned huggingface_hub. transformers 4.57.3 REQUIRES huggingface_hub<1.0,
# so pin both. flash/sage-attn are CUDA-only — skip on Mac (falls back to sdpa).
log "Installing node deps (Mac-correct, versions pinned)"
pip install "transformers==4.57.3" "huggingface_hub>=0.34,<1.0" \
  librosa soundfile accelerate numpy scipy safetensors einops tiktoken sentencepiece sox onnxruntime

# 5) models — the node's OWN downloader (auto-detects ComfyUI/models/qwen-tts).
# Left un-accelerated for reliability: hf_transfer can silently hang on large
# files over some networks, and its extra can bump huggingface_hub past 1.0
# (breaking transformers). If your network is solid, opt in yourself:
#   pip install hf_transfer && export HF_HUB_ENABLE_HF_TRANSFER=1
# An HF token avoids unauthenticated rate-limit stalls:  hf auth login
log "Downloading Qwen3-TTS models ($MODEL_SET) — the big step (a HF token avoids rate-limit stalls)"
cd "$NODE_DIR"
# shellcheck disable=SC2086
python download_models.py $MODEL_SET

cat <<EOF

✅ Voice sidecar setup complete.

Launch it (leave this running while you use voice):
    PYTORCH_ENABLE_MPS_FALLBACK=1 "$COMFY_DIR/venv/bin/python" "$COMFY_DIR/main.py" --listen 127.0.0.1 --port $PORT

Then enable voice in AI Directive and restart the backend:
    export AIDIR_VOICE_ENABLED=1          # AIDIR_COMFYUI_BASE defaults to http://localhost:$PORT
Open the Voices page → it should show "reachable" + node installed.
EOF
