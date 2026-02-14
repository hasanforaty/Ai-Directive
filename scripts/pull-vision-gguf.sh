#!/usr/bin/env bash
#
# Download a VISION model as raw .gguf FILES into ./model-downloads, so you can
# carry them to another machine. A vision model is TWO files: the language GGUF
# and the vision projector (mmproj) GGUF — this fetches both.
#
# Run in your own terminal (resumable; Ctrl-C and re-run to continue):
#     bash scripts/pull-vision-gguf.sh
#
# HOW TO USE THE FILES once copied to the PC:
#   * llama.cpp (works directly):
#       llama-server -m Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf \
#                    --mmproj mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf
#   * Ollama: it CANNOT import a separate mmproj via a Modelfile. To run this
#     model in Ollama on the PC, instead either:
#       - run `ollama pull qwen2.5vl:7b` on the PC, OR
#       - copy this project's ./models folder (the Ollama store) to the PC after
#         pulling once — projector included, nothing to import.
#
set -u

REPO="ggml-org/Qwen2.5-VL-7B-Instruct-GGUF"
BASE="https://huggingface.co/$REPO/resolve/main"
FILES=(
  "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf"          # ~4.7 GB  language model
  "mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf"       # ~1.4 GB  vision projector
)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="$ROOT/model-downloads"
LOG="$DIR/vision-download.log"
mkdir -p "$DIR"

log() { echo "$(date '+%H:%M:%S') $*" | tee -a "$LOG"; }

log "=== downloading $REPO into $DIR ==="
for F in "${FILES[@]}"; do
  OUT="$DIR/$F"
  log "--> $F"
  # -L follow redirects, -C - resume a partial file, --retry survive blips.
  if curl -fL -C - --retry 5 --retry-delay 5 --retry-all-errors \
          -o "$OUT" "$BASE/$F"; then
    log "    done: $(du -h "$OUT" | cut -f1)"
  else
    log "    FAILED: $F (re-run this script to resume)"
    exit 1
  fi
done

log "=== complete. Files in $DIR: ==="
ls -lh "$DIR"/*.gguf | tee -a "$LOG"
