#!/usr/bin/env bash
# Unattended mass download of coding-model GGUF FILES (no install — just files,
# to transfer to the PC and import via the app's "Import a model file").
#
# Robust for overnight: resumes interrupted files, retries on failure, guards
# disk space, and logs everything to model-downloads/mass-download.log so you
# can read a full report later.
set -u

ROOT="$(cd "$(dirname "$0")" && pwd)"
DIR="$ROOT/model-downloads"
LOG="$DIR/mass-download.log"
SAFETY_BYTES=$((10 * 1024 * 1024 * 1024))   # never fill past ~10GB free
mkdir -p "$DIR"

log()        { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
free_bytes() { echo $(( $(df -k "$DIR" | tail -1 | awk '{print $4}') * 1024 )); }
fsize()      { stat -f%z "$1" 2>/dev/null || echo 0; }
human()      { awk "BEGIN{printf \"%.1fGB\", $1/1073741824}"; }

# name | url | expected_bytes   (ordered smallest -> largest)
ITEMS=(
"Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf|https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF/resolve/main/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf|4683074336"
"DeepSeek-Coder-V2-Lite-Instruct-Q4_K_M.gguf|https://huggingface.co/bartowski/DeepSeek-Coder-V2-Lite-Instruct-GGUF/resolve/main/DeepSeek-Coder-V2-Lite-Instruct-Q4_K_M.gguf|10364416768"
"Codestral-22B-v0.1-Q4_K_M.gguf|https://huggingface.co/bartowski/Codestral-22B-v0.1-GGUF/resolve/main/Codestral-22B-v0.1-Q4_K_M.gguf|13341237600"
"Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf|https://huggingface.co/bartowski/Qwen2.5-Coder-32B-Instruct-GGUF/resolve/main/Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf|19851336672"
)

log "================ MASS DOWNLOAD STARTED ================"
log "dir: $DIR"
log "free at start: $(human "$(free_bytes)")"
total=0; for it in "${ITEMS[@]}"; do IFS='|' read -r f u e <<< "$it"; total=$((total + e)); done
log "queued ${#ITEMS[@]} files, total $(human $total)"

ok=0; fail=0; skip=0
for it in "${ITEMS[@]}"; do
  IFS='|' read -r fname url expected <<< "$it"
  out="$DIR/$fname"

  if [ "$(fsize "$out")" = "$expected" ]; then
    log "SKIP  $fname (already complete)"; skip=$((skip + 1)); continue
  fi
  need=$(( expected - $(fsize "$out") + SAFETY_BYTES ))
  if [ "$(free_bytes)" -lt "$need" ]; then
    log "SKIP  $fname — low disk (need ~$(human $need), free $(human "$(free_bytes)"))"
    skip=$((skip + 1)); continue
  fi

  log "START $fname ($(human $expected))"
  tries=0
  until curl -sS --show-error -L -C - --fail -o "$out" "$url" 2>>"$LOG"; do
    tries=$((tries + 1))
    if [ "$tries" -ge 40 ]; then log "FAIL  $fname after $tries attempts"; break; fi
    log "  retry $fname #$tries (resuming)…"; sleep 10
  done

  actual=$(fsize "$out")
  if [ "$actual" = "$expected" ]; then
    log "DONE  $fname ($(human $actual))"; ok=$((ok + 1))
  else
    log "INCOMPLETE $fname: $(human $actual) of $(human $expected)"; fail=$((fail + 1))
  fi
done

log "---------------- SUMMARY ----------------"
log "done: $ok   incomplete/failed: $fail   skipped: $skip"
log "files in $DIR:"
for it in "${ITEMS[@]}"; do
  IFS='|' read -r f u e <<< "$it"
  log "  $(human "$(fsize "$DIR/$f")") / $(human $e)  $f"
done
log "free at end: $(human "$(free_bytes)")"
log "================ MASS DOWNLOAD FINISHED ================"
