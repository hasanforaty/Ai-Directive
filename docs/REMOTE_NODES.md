<!-- AI-DOC
covers: planned remote AI Directive node architecture, future backend/frontend/CLI work
directive: Update this design before implementing remote-node code or changing
           remote-node phase boundaries.
last-verified: 2026-06-28
-->

# Remote AI Directive Nodes

Status: phases 1-6 plus the serving-node share panel are implemented. An AI Directive app can now serve as a
token-protected stateless node via `/api/node/health`, `/api/node/models`, and
`/api/node/complete`, and a controller can store trusted node definitions via
`/api/remote-nodes`. Reachable enabled nodes now appear in `/api/models` as
`remote/<node_slug>/<node_model_id>` and model calls route through the node.
Settings can show this app's share URLs, generate/rotate a Settings-managed
serving token, and add/check/enable/disable/delete nodes.

Goal: let one AI Directive app use models hosted by other trusted AI Directive
apps on the LAN or a private network, without moving conversations, agent
workspaces, or tool execution to the remote machine.

## Core Decisions

- The initiating app is the **controller**. It owns conversations, context
  windows, summaries, workflow runs, agent sessions, approvals, and workspaces.
- A remote app is a **node**. In v1 it is mostly a stateless inference provider:
  list models, report health, and run a completion request.
- Remote model ids are namespaced as `remote/<node_slug>/<model_id>`.
- Context is built locally by the controller, then sent to the remote node for
  that one model call. The remote node must not persist conversation history.
- Agent tools run on the controller in v1. Remote nodes do not receive tool
  permissions and do not execute workspace commands.
- Authentication is mandatory before a node lists or runs models.

## Mental Model

```mermaid
flowchart LR
  UI["Controller UI / CLI"] --> API["Controller FastAPI"]
  API --> DB["Controller SQLite"]
  API --> Registry["registry.py model hub"]
  Registry --> Local["Local Ollama / cloud providers"]
  Registry --> Remote["Remote node over HTTPS or LAN HTTP + token"]
  Remote --> RemoteOllama["Node-local Ollama / cloud providers"]
```

The controller treats a node like another provider in the model hub, but with a
trusted AI Directive protocol instead of provider-specific cloud APIs.

## Node API

All routes live under `/api/node/*` and require a bearer token. The token comes
from `AIDIR_NODE_TOKEN` when that env var is set, otherwise from the encrypted
Settings-managed `node_serving_token_ciphertext` setting. If neither exists, or
the encrypted token is locked/invalid, node-serving routes return 503 before
exposing model metadata.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/node/health` | Node identity, version, protocol version, time, and basic readiness |
| GET | `/api/node/models` | Chat-capable node-local models and metadata |
| POST | `/api/node/complete` | SSE completion using one node-local model and controller-supplied messages |

`/api/node/complete` always uses the node's `single_chat` pattern with empty
pattern options. It rejects `remote/...` model ids so a node cannot recursively
route through another remote node. Successful streams include a final
`status {phase:"usage"}` frame with estimated token/duration telemetry for the
controller and CLI.

`/api/node/models` response shape should normalize into the existing `Model`
shape:

```json
{
  "node": {"id": "studio-mac", "name": "Studio Mac", "version": "0.1"},
  "models": [
    {
      "id": "ollama/qwen2.5-coder:7b",
      "label": "qwen2.5-coder:7b",
      "provider": "ollama",
      "type": "local",
      "available": true,
      "chat": true,
      "context_length": 8192
    }
  ]
}
```

The controller rewrites that row to:

```json
{
  "id": "remote/studio-mac/ollama/qwen2.5-coder:7b",
  "label": "qwen2.5-coder:7b",
  "provider": "remote:studio-mac",
  "type": "cloud",
  "available": true,
  "chat": true
}
```

Use `type:"cloud"` in the controller because the model is not installed on the
controller machine and should not appear in local install/remove flows.

## Context And Storage

Controller-owned:

- conversations and messages
- rolling summaries
- per-model context budgeting
- attachment metadata and extracted text/image payloads
- workflow and agent session records
- workspaces and generated files

Node-owned:

- local model inventory
- model runtime state and warm models
- node-local provider keys if the node itself uses cloud providers
- short-lived request handling

The controller sends the full message list needed for a turn to
`/api/node/complete`. A node may keep transient process logs for debugging, but
the protocol should not require or expose node-side conversation storage.

## Authentication

V1 should use per-node bearer tokens:

- The serving node shows reachable URL candidates and can generate/rotate a token
  in Settings.
- The controller stores `{name, base_url, token}` encrypted with the same
  provider-secret mechanism or a dedicated encrypted `remote_nodes` table.
- Settings-managed serving tokens are shown once after creation/rotation; saved
  node tokens are never shown again after creation. Users can rotate them.
- Node routes reject missing/invalid tokens before doing model discovery.

Token storage choice for implementation:

- A dedicated `remote_nodes` table stores name, slug, base URL, enabled flag,
  encrypted token ciphertext, and last health fields.
- Store tokens encrypted, not plaintext. If encryption is locked, new node
  writes and token updates are rejected.

## Model Ids And Duplicate Models

Do not dedupe remote models against local/cloud models. Same upstream model on
different machines is a different route with different latency, hardware,
availability, privacy, and cost.

Examples:

- `ollama/qwen2.5-coder:7b`
- `remote/studio-mac/ollama/qwen2.5-coder:7b`
- `remote/gpu-box/ollama/qwen2.5-coder:7b`

Model selectors should group these under the remote node provider label, not
merge them.

## CLI Behavior

The CLI remains thin:

- `aidir models` lists whatever `/api/models` returns, including remote ids.
- `aidir ask --model remote/studio-mac/ollama/qwen2.5-coder:7b ...` works with
  no CLI-specific routing.
- The CLI does not store node tokens. Node configuration belongs to the backend
  Settings UI/API.
- If a remote node is offline, CLI errors should come from the backend as normal
  `BackendError` messages.

## Security Boundaries

V1 remote nodes are inference-only:

- no remote filesystem browsing
- no remote command execution
- no remote agent workspace execution
- no remote MCP tool execution
- no implicit LAN trust

Remote nodes should enforce:

- bearer-token auth
- per-node request timeouts
- per-node max forwarded request size
- allowed model id validation
- clear CORS behavior: node APIs are backend-to-backend, not browser-to-node
- request audit events without storing prompt/response bodies by default

V2 hardening stores `timeout_seconds` and `max_request_bytes` per configured
controller-side node. The controller rejects an oversized completion payload
before sending prompts to the remote node, applies the node timeout to health,
model-list, and completion calls, persists last check latency/model count, and
writes safe audit rows for checks and completions. The serving node also writes
safe `serve_complete` audit rows and Settings reports warnings when the current
share URL is loopback or no private IPv4 address is detected.

If later versions add remote tools or remote workspaces, that must be a separate
design with stronger authorization and user-visible approval boundaries.

## Implementation Phases

Use one worktree per phase and do not overlap with other sessions touching the
listed files.

1. **Design doc**: this file plus roadmap/architecture links.
2. **Node server API**: add `/api/node/health`, `/api/node/models`, and
   `/api/node/complete`; token validation; tests. **Done.**
   Likely files: `backend/app/main.py`, `backend/app/security.py`,
   `docs/API.md`, `docs/backend/core.md`.
3. **Controller node registry**: store node definitions and encrypted tokens;
   add list/add/update/remove endpoints; tests. **Done.**
   Likely files: `backend/app/db.py`, `backend/app/main.py`,
   `backend/app/config.py`, `docs/DATA_MODEL.md`, `docs/API.md`.
4. **Model hub routing**: discover remote models and route
   `remote/<node>/<model>` through `registry.resolve` or a remote-completion
   adapter. **Done via `model_runtime.acompletion`.**
   Likely files: `backend/app/registry.py`, pattern/model-call helpers.
5. **Settings UI**: add "Remote nodes" management under Settings with connect,
   test, enable/disable, token rotation, and last error state. **Done.**
   Likely files: `frontend/src/api.ts`, `frontend/src/types.ts`,
   `frontend/src/components/SettingsPage.tsx`.
6. **CLI smoke coverage**: add unit coverage that model resolution accepts
   remote ids; run `aidir models` against a live backend. **Unit coverage done.**
7. **Hardening pass**: timeouts, error messages, audit events, and docs.
   **Done:** per-node timeout/request-size policy, check latency/model count,
   serving warnings, and safe audit events are implemented.

During phases 2-5, avoid parallel work on `main.py`, `registry.py`, `db.py`,
`frontend/src/api.ts`, and `frontend/src/types.ts` unless one session explicitly
owns the integration branch.

## Test Plan

- Backend unit tests for token validation, model id validation, node CRUD, and
  remote route resolution.
- Mocked async tests for node model discovery and node completion streaming.
- Frontend build/typecheck after Settings UI changes.
- CLI tests for resolving `remote/<node>/<model>` ids.
- Manual smoke:
  - start two app instances on different ports
  - add one as a node in the other
  - verify `/api/models` includes the remote model
  - run one chat turn through the remote model
  - turn the node off and confirm graceful error messaging

## Non-Goals For V1

- distributed conversation storage
- remote agent tool execution
- remote workspace mounts
- automatic peer discovery on the LAN
- public internet exposure guidance
- multi-controller shared state synchronization
