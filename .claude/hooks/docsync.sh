#!/usr/bin/env bash
# Docs-sync reminder (enforces the CLAUDE.md prime directive).
# PostToolUse hook on Edit|Write: maps the edited file to the doc that covers it
# and injects a reminder to update that doc in the same change.
input=$(cat)
f=$(printf '%s' "$input" | jq -r '.tool_input.file_path // empty' 2>/dev/null)
[ -z "$f" ] && exit 0

doc=""
case "$f" in
  */backend/app/patterns/agent.py|*/backend/app/tools.py|*/backend/app/sandbox.py|*/backend/app/agents/*) doc="docs/backend/agent.md" ;;
  */backend/app/patterns/*.py)                                                      doc="docs/backend/patterns.md" ;;
  */backend/app/workflow.py|*/backend/app/scheduler.py)                             doc="docs/backend/workflow.md" ;;
  */backend/app/db.py)                                                              doc="docs/DATA_MODEL.md" ;;
  */backend/app/main.py)                                                            doc="docs/API.md + docs/backend/core.md" ;;
  */backend/app/providers/*)                                                        doc="docs/backend/providers.md" ;;
  */backend/app/config.py|*/backend/app/registry.py|*/backend/app/structured.py|*/backend/app/context.py|*/backend/app/catalog.py) doc="docs/backend/core.md" ;;
  */frontend/src/*)                                                                 doc="docs/frontend.md" ;;
  */cli/*)                                                                          doc="docs/cli.md" ;;
esac
[ -z "$doc" ] && exit 0

msg="📝 Docs sync (CLAUDE.md prime directive): you edited \`$(basename "$f")\`. If its behavior, contract, endpoints, schema, or public API changed, update $doc in THIS same change and bump its AI-DOC last-verified date."
jq -cn --arg m "$msg" '{hookSpecificOutput:{hookEventName:"PostToolUse",additionalContext:$m}}'
