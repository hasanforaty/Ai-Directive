#!/usr/bin/env bash
# Start backend (FastAPI :8000) and frontend (Vite :5173) together.
# Ctrl-C stops both.
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"

cleanup() { kill 0 2>/dev/null; }
trap cleanup EXIT

echo "→ backend  http://localhost:8000"
( cd "$ROOT/backend" && uv run uvicorn app.main:app --port 8000 --reload ) &

echo "→ frontend http://localhost:5173"
( cd "$ROOT/frontend" && npm run dev ) &

wait
