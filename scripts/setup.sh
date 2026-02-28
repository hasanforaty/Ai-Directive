#!/usr/bin/env bash
# One-shot install for a fresh clone: backend + CLI (uv) and frontend (npm).
# All dependencies come from the lockfiles, so this is reproducible — no manual
# package installs. See docs/MAINTENANCE.md for what's managed where.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$here"

echo "==> Backend (uv sync)"
( cd backend && uv sync )

echo "==> CLI (uv sync)"
( cd cli && uv sync )

echo "==> Frontend (npm install)"
( cd frontend && npm install )

cat <<'DONE'

Setup complete.

  Start the app (dev):   ./dev.sh           # backend :8000 + frontend :5173
  Or with Docker:        docker compose up  # http://localhost:8080

Optional services (off by default):
  Observability (Langfuse):  docker compose --profile observability up
                             then set LANGFUSE_* in .env (see docs/MAINTENANCE.md)
DONE
