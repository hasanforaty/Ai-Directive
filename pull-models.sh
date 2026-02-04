#!/usr/bin/env bash
# Reliable bulk model download — for grabbing many models overnight.
#
# Why not the app UI for this? The app's download runs in the browser, so it
# stops if the tab closes or the laptop sleeps. This uses the Ollama CLI
# directly: it runs in your terminal, resumes interrupted layers automatically,
# and retries on failure — so you can leave it running and walk away. The models
# land in the same place the app uses, so they show up as installed afterwards.
#
# Usage:
#   1. Edit the MODELS list below (exact names from ollama.com/library).
#   2. Make sure Ollama is running (the app starts it, or: `ollama serve`).
#   3. ./pull-models.sh
#
# Optional: keep the Mac awake while it runs ->  caffeinate -i ./pull-models.sh

set -u
OLLAMA="${OLLAMA_BIN:-/opt/homebrew/opt/ollama/bin/ollama}"

MODELS=(
  llama3.2:3b
  qwen2.5:3b
  gemma2:2b
  # add as many as you want, one per line, e.g.:
  # llama3.1:8b
  # qwen3:8b
  # deepseek-r1:7b
)

[ -x "$OLLAMA" ] || OLLAMA="ollama"   # fall back to PATH

echo "Pulling ${#MODELS[@]} models. Interrupted pulls auto-resume."
fail=()
for m in "${MODELS[@]}"; do
  echo
  echo "=== $m ==="
  tries=0
  until "$OLLAMA" pull "$m"; do
    tries=$((tries + 1))
    if [ "$tries" -ge 20 ]; then
      echo "  !! $m failed after $tries tries — skipping."
      fail+=("$m")
      break
    fi
    echo "  $m interrupted — retry $tries in 5s (Ollama resumes where it left off)…"
    sleep 5
  done
done

echo
if [ "${#fail[@]}" -eq 0 ]; then
  echo "✅ All models downloaded."
else
  echo "⚠ Finished, but these failed: ${fail[*]}"
fi
