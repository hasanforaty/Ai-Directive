<!-- AI-DOC
covers: frontend/src/**
directive: If you add a page/component, change the API client, the shared types,
           or the app's state/navigation model, update this file in the same
           change. Keep the component table accurate.
last-verified: 2026-06-23
-->

# Frontend

React + Vite + TypeScript, no router — a single `App.tsx` with a left **NavRail**
that switches a `view`. The Vite dev server proxies `/api` to FastAPI (:8000),
so the browser talks to one origin.

## Shape
- **`main.tsx`** — mounts `<App/>`.
- **`App.tsx`** — top-level state and orchestration: `models`, `conversations`,
  the active conversation, the selected `modelId` / council `members`+`judge` /
  group `participants`, and `view`. The active page maps to a pattern
  (`chat→single_chat`, `council→council`, `group→group_chat`); each page keeps
  its own conversation `kind`. `navigate()` swaps page + history. Renders
  Models / Workflows / Agent pages directly, else the chat workspace.
- **`api.ts`** — the single API client. Plain `fetch` wrappers returning typed
  data, plus two SSE helpers: `streamChat` (chat turns) and `streamSSE` (model
  pulls, file imports, and URL/Hugging-Face GGUF downloads — `streamPull`/
  `streamImport`/`streamDownload`). **All server calls go through here** — add a
  method rather than fetching inline in a component.
- **`types.ts`** — shared interfaces mirroring the backend payloads (`Model`,
  `Conversation`, `Message`, `StreamEvent`, `Workflow*`, `Agent*`, `Library*`,
  `Hf*`, …). Keep in sync with the backend response shapes.
- **`downloadStore.ts`** — a tiny global store (`useDownloads`) tracking
  in-flight model downloads so progress survives page switches; a completed
  download refreshes the model pickers.

## Components
| Component | Role |
|---|---|
| `NavRail` | left nav; defines the `View` union (chat/council/group/agent/workflows/models) |
| `ChatView` | the message thread + composer; renders streamed turns |
| `ConversationList` | per-page history sidebar (new / select / delete) |
| `CouncilControls` / `CouncilMessage` | pick panel+judge; render a council turn (collapsible panel) |
| `GroupControls` | pick the AIs in a group chat |
| `Markdown` | render assistant markdown / code blocks |
| `Collapsible` | shared show/hide wrapper |
| `ModelsPage` | the "Add AI" page — library, install/uninstall, search (Ollama + HF), import/download |
| `WorkflowsPage` | workflow builder (card canvas), run viewer, history; **✨ Build with AI** drafts a workflow from a goal (`/api/workflows/plan`) into the editor for review + Run; uses `SubStepEditor`, `ScheduleBuilder`, `PathPicker` |
| `SubStepEditor` | edit one workflow step (incl. nested `map` sub-step) |
| `ScheduleBuilder` | friendly schedule → cron |
| `PathPicker` | server-side filesystem picker (`/api/fs/*`) |
| `AgentPage` | run an agent (or the **Team** pipeline via the toggle), live step timeline, approve/reject bar, workspace files, history replay; renders any role sub-agent's sub-steps inline; **Attach data** (PathPicker) for the data-analysis agent and inline chart/image preview of `.png` outputs (via `/api/agent/{id}/file`) |
| `SettingsModal` | edit the Ollama host |

## Conventions
- New page = add to the `View` union + `PAGES` in `NavRail.tsx`, render it in
  `App.tsx`, give it an `api.ts` method + `types.ts` types.
- Background runs (workflow/agent) use **poll-the-record** loops (see
  `WorkflowsPage.run` / `AgentPage.run`), not long-held requests.
- Styles live in `App.css` (class-based; agent classes are `ag-*`, workflow
  `wf-*`). Update this doc when the component set changes.
