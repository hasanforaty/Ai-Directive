#!/usr/bin/env bash
#
# Pull an Ollama model into the project's MOVABLE ./models folder.
#
# Run this in YOUR OWN terminal (not from inside Claude) so you control it:
#     bash scripts/pull-model.sh            # defaults to qwen2.5vl:7b
#     bash scripts/pull-model.sh qwen2.5vl:3b
#
# Ctrl-C stops it; re-run to resume (Ollama caches by layer).
#
# STORE LOCATION
#   This sets OLLAMA_MODELS=./models. For this to be bullet-proof regardless of
#   how Ollama gets launched, do the ONE-TIME symlink (see scripts/README or the
#   chat): point ~/.ollama/models at this folder. Then host dev and Docker share
#   one movable model folder and there's no "which store?" confusion.
#
# NOTE: a 'pull' talks to the RUNNING server, and that server's store is where
# blobs land. So this script never restarts a running server (doing so races on
# the port and yields 'Error: EOF'); it only starts one if none is up.
#
set -euo pipefail

MODEL="${1:-qwen2.5vl:7b}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STORE="$REPO_DIR/models"
OLLAMA_BIN="${OLLAMA_BIN:-/opt/homebrew/opt/ollama/bin/ollama}"

mkdir -p "$STORE"
export OLLAMA_MODELS="$STORE"
echo "==> Ollama store: $OLLAMA_MODELS"

if curl -sf http://localhost:11434/api/tags >/dev/null 2>&1; then
  echo "==> Using the already-running Ollama server (its store receives the blobs)."
else
  echo "==> Starting 'ollama serve' (logs: /tmp/ollama-serve.log)"
  "$OLLAMA_BIN" serve >/tmp/ollama-serve.log 2>&1 &
  until curl -sf http://localhost:11434/api/tags >/dev/null 2>&1; do sleep 0.5; done
fi

echo "==> Pulling $MODEL  (Ctrl-C to stop, re-run to resume)"
"$OLLAMA_BIN" pull "$MODEL"

echo
echo "==> Done. Installed models:"
"$OLLAMA_BIN" list
