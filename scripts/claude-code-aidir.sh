#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROUTE_ID="${1:-}"

if [[ -z "$ROUTE_ID" ]]; then
  echo "Usage: AIDIR_GATEWAY_TOKEN=<token> scripts/claude-code-aidir.sh <gateway-route-id> [claude-command]" >&2
  echo "Example: AIDIR_GATEWAY_TOKEN=aidir_... scripts/claude-code-aidir.sh 1 claude" >&2
  exit 2
fi

shift || true
CLAUDE_COMMAND="${*:-claude}"

cd "$ROOT/cli"
uv run aidir gateway claude-code "$ROUTE_ID" --run --command "$CLAUDE_COMMAND"
