#!/usr/bin/env bash
#
# Download MiniCPM-V 4.5 as raw .gguf FILES into ./model-downloads, to carry to
# another machine. Like a vision model it's TWO files: the language GGUF and the
# vision projector (mmproj) GGUF.
#
# Run in your own terminal (resumable; Ctrl-C and re-run to continue):
#     bash scripts/pull-minicpm-gguf.sh           # Q4_K_M (~5.0 GB) + mmproj
#     QUANT=Q8_0 bash scripts/pull-minicpm-gguf.sh # higher precision (~8.7 GB)
#
# USE THE FILES once copied to the PC:
#   * llama.cpp:  llama-server -m MiniCPM-V-4_5-Q4_K_M.gguf --mmproj mmproj-model-f16.gguf
#   * This app:   Models page -> import a model file -> pick the model gguf as
#                 the path and mmproj-model-f16.gguf as the projector.
#   * Ollama CLI: it can't import a separate mmproj; use the app import above,
#                 or `ollama pull minicpm-v4.5` on the PC instead.
#
set -u

QUANT="${QUANT:-Q4_K_M}"
REPO="openbmb/MiniCPM-V-4_5-gguf"
BASE="https://huggingface.co/$REPO/resolve/main"
FILES=(
  "MiniCPM-V-4_5-${QUANT}.gguf"   # language model
  "mmproj-model-f16.gguf"          # vision projector (~1.1 GB)
)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="$ROOT/model-downloads"
LOG="$DIR/minicpm-download.log"
mkdir -p "$DIR"
log() { echo "$(date '+%H:%M:%S') $*" | tee -a "$LOG"; }

log "=== downloading MiniCPM-V 4.5 ($QUANT) into $DIR ==="
for F in "${FILES[@]}"; do
  log "--> $F"
  if curl -fL -C - --retry 5 --retry-delay 5 --retry-all-errors -o "$DIR/$F" "$BASE/$F"; then
    log "    done: $(du -h "$DIR/$F" | cut -f1)"
  else
    log "    FAILED: $F (re-run this script to resume)"; exit 1
  fi
done
log "=== complete ==="
ls -lh "$DIR"/MiniCPM-V*.gguf "$DIR"/mmproj-model-f16.gguf 2>/dev/null | tee -a "$LOG"
