#!/usr/bin/env bash
#
# Pull an Ollama model into the project's MOVABLE ./models folder.
#
# Run this in YOUR OWN terminal (not from inside Claude) so you control it:
#     bash scripts/pull-model.sh            # defaults to qwen2.5vl:7b
#     bash scripts/pull-model.sh qwen2.5vl:3b
#     bash scripts/pull-model.sh llava:7b
#
# Ctrl-C stops it; re-run to resume (Ollama caches by layer).
#
# WHY THIS EXISTS
#   docker-compose mounts ./models as Ollama's home (./models:/root/.ollama),
#   but the host dev Ollama defaults to ~/.ollama/models. This script points
#   the host Ollama at ./models too, so ONE movable folder serves both host and
#   Docker. Back it up or move it by copying that single folder.
#
set -euo pipefail

MODEL="${1:-qwen2.5vl:7b}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STORE="$REPO_DIR/models"
DEFAULT_STORE="$HOME/.ollama/models"
OLLAMA_BIN="${OLLAMA_BIN:-/opt/homebrew/opt/ollama/bin/ollama}"

mkdir -p "$STORE"

# --- one-time migration -----------------------------------------------------
# If ./models is empty but the default store has models, move them in so your
# existing models keep working and you don't download anything twice. Safe and
# idempotent: only runs when ./models is empty.
if [ -d "$DEFAULT_STORE" ] \
   && [ -z "$(ls -A "$STORE" 2>/dev/null)" ] \
   && [ -n "$(ls -A "$DEFAULT_STORE" 2>/dev/null)" ]; then
  echo "==> One-time: moving existing models from $DEFAULT_STORE into $STORE"
  mv "$DEFAULT_STORE"/* "$STORE"/
fi

export OLLAMA_MODELS="$STORE"
echo "==> Ollama store: $OLLAMA_MODELS"

# --- ensure a server is running that uses THIS store ------------------------
# A pull talks to a running server, and the server decides where blobs land.
# If one is already up (likely on the default store), restart it bound to ./models.
if curl -sf http://localhost:11434/api/tags >/dev/null 2>&1; then
  echo "==> Ollama already running; restarting it bound to $STORE"
  # If you started Ollama via 'brew services', stop it that way instead:
  #     brew services stop ollama
  pkill -x ollama 2>/dev/null || true
  sleep 1
fi

echo "==> Starting 'ollama serve' (logs: /tmp/ollama-serve.log)"
OLLAMA_MODELS="$STORE" "$OLLAMA_BIN" serve >/tmp/ollama-serve.log 2>&1 &
until curl -sf http://localhost:11434/api/tags >/dev/null 2>&1; do sleep 0.5; done

# --- pull -------------------------------------------------------------------
echo "==> Pulling $MODEL  (Ctrl-C to stop, re-run to resume)"
OLLAMA_MODELS="$STORE" "$OLLAMA_BIN" pull "$MODEL"

echo
echo "==> Done. '$MODEL' now lives in: $STORE"
echo "    The server is still running and bound to ./models, so the app sees it."
echo "    Installed models:"
OLLAMA_MODELS="$STORE" "$OLLAMA_BIN" list
