#!/usr/bin/env bash
# Start backend (FastAPI :8000) and frontend (Vite :5173) together.
# Ctrl-C stops both.
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"

cleanup() { kill 0 2>/dev/null; }
trap cleanup EXIT

if [[ "${AIDIR_WEB_ENABLED:-1}" != "0" && -z "${AIDIR_SEARXNG_URL:-}" ]]; then
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    echo "→ searxng http://localhost:8888"
    if ( cd "$ROOT" && docker compose up -d searxng >/dev/null ); then
      export AIDIR_SEARXNG_URL="http://localhost:8888"
    else
      echo "  SearXNG did not start; Web search will show unhealthy in Dev."
    fi
  else
    echo "→ searxng skipped (Docker unavailable); Web search will show disabled/unhealthy in Dev."
  fi
fi

echo "→ backend  http://localhost:8000"
( cd "$ROOT/backend" && uv run uvicorn app.main:app --port 8000 --reload ) &

echo "→ frontend http://localhost:5173"
( cd "$ROOT/frontend" && npm run dev ) &

wait
