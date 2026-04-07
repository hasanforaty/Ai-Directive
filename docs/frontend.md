<!-- AI-DOC
covers: frontend/src/**
directive: If you add a page/component, change the API client, the shared types,
           or the app's state/navigation model, update this file in the same
           change. Keep the component table accurate.
last-verified: 2026-06-27
-->

# Frontend

React + Vite + TypeScript, no router — a single `App.tsx` with a left **NavRail**
that switches a `view`. The Vite dev server proxies `/api` to FastAPI (:8000),
so the browser talks to one origin.

## Styling: Tailwind v4 + shadcn/ui (sleek dark)
Styling is **Tailwind CSS v4** (the `@tailwindcss/vite` plugin; no `tailwind.config.js`)
plus **shadcn/ui** primitives (new-york style) in `src/components/ui/*`. The design
is dark-only with the indigo accent (`#6d6af0`) as the primary color. `src/index.css`
is the single source of truth for tokens: the raw palette vars (`--bg/--panel/
--panel-2/--border/--text/--accent/...`) are mapped onto shadcn's semantic tokens
(`--color-background`, `--color-primary`, …) via `@theme inline`. `cn()` in
`src/lib/utils.ts` merges class names. Icons are `lucide-react`; toasts are `sonner`.
The legacy hand-written `App.css` is retained only as a compatibility import;
current styling should use Tailwind classes, shadcn primitives, and shared rules
in `index.css`.

## Shape
- **`main.tsx`** — mounts `<App/>`.
- **`App.tsx`** — top-level state and orchestration: `models`, `conversations`,
  the active conversation, the selected `modelId` / council `members`+`judge` /
  group `participants`, and `view`. The active page maps to a pattern
  (`chat→single_chat`, `council→council`, `group→group_chat`); each page keeps
  its own conversation `kind`. `navigate()` swaps page + history. Renders
  Models / Workflows / Agent / Knowledge pages directly, else the chat workspace.
  The chat header has **Docs/Web grounding toggles** (`useDocs`/`useWeb`) passed
  to `streamChat` as `use_docs`/`use_web`; the `status {phase:"sources"}` event is
  captured onto the assistant message's `sources` for the `SourcesStrip`.
- **`api.ts`** — the single API client. Plain `fetch` wrappers returning typed
  data, MCP server/tool management (`mcpServers`, `setMcpServer`, `refreshMcp`,
  `tools`), agent-role catalog management (`agentRoles`, `agentRoleCatalog`,
  `installAgentRole`), agent-skill management (`agentSkills`,
  `reloadAgentSkills`, `agentSkillCatalog`, `installAgentSkill`), quarantined
  GitHub role/skill imports (`previewAgentImport`, `installAgentImport`),
  remote AI Directive node registry management (`remoteNodes`,
  `createRemoteNode`, `updateRemoteNode`, `checkRemoteNode`,
  `deleteRemoteNode`), chat attachment
  upload (`uploadChatAttachment`), plus two SSE helpers:
  `streamChat` (chat turns) and `streamSSE` (model pulls, file imports, and
  URL/Hugging-Face GGUF downloads — `streamPull`/`streamImport`/
  `streamDownload`). **All server calls go through here** — add a method rather
  than fetching inline in a component.
- **`types.ts`** — shared interfaces mirroring the backend payloads (`Model`,
  `Conversation`, `Message`, `StreamEvent`, `Workflow*`, `Agent*`, `Library*`,
  `Hf*`, `ToolSpec`, `McpServer`, …). Keep in sync with the backend response
  shapes.
- **`downloadStore.ts`** — a tiny global store (`useDownloads`) tracking
  in-flight model downloads so progress survives page switches; a completed
  download refreshes the model pickers.
- **`lib/exportMarkdown.ts`** — browser-side Markdown exporters for chat/council/
  group conversations and agent runs; uses Blob downloads only, with no API
  dependency.

## Components
| Component | Role |
|---|---|
| `NavRail` | left nav; defines the `View` union (chat/council/group/agent/workflows/knowledge/models/settings) |
| `ChatView` | the message thread + composer; renders streamed turns in an ARIA live log, keeps streaming scroll stable, groups multi-participant replies into branch/compare rounds, uploads local attachment drafts (paperclip, drag/drop, removable chips, size checks, uploading/error states, optimistic message previews), uses served attachment URLs for reloadable image previews, exports the conversation to Markdown, and renders a `SourcesStrip` (doc/web citation chips) under any grounded answer |
| `ConversationList` | per-page history sidebar (new / search / select / delete) |
| `ModelSelector` | reusable searchable grouped model picker for chat contexts: clipped popover trigger, Local/Cloud filter chips, compact provider sections with an internal scroll area, keyboard navigation, and disabled unavailable cloud rows; also exports the multi-select list used by Council/Group. Gateway duplicates are intentionally separate rows, e.g. direct Anthropic vs OpenRouter vs AgentRouter for the same Claude family, because billing/routing differ |
| `ParticipantPicker` | shared dialog for choosing Council panel / Group room members — a header button shows a summary ("Members (3) · judge …") and reuses `ModelSelector`'s searchable grouped multi-list; Council also picks the judge with the same searchable single-model selector. Replaces the old inline CouncilControls/GroupControls |
| `CouncilMessage` | render a council turn with judge output plus branch/compare controls for member answers |
| `Markdown` | render assistant markdown / code blocks |
| `Collapsible` | shared show/hide wrapper |
| `ModelsPage` | the full-width "Add AI" page, organized into **tabs** (`@/components/ui/tabs`): **My models** (a compact `MemoryPanel` summary bar at the top, then the installed grid + filters), **Add** (library search/Popular in a bounded scrollable panel with sticky header + **Clear**; import/Hugging-Face download behind an **Advanced** collapse), and **Cloud** (shown only when a cloud key is set — every keyed provider's cloud models **grouped by provider** with search/provider/free-paid/capability filters, per-model activate/deactivate toggles, no download, and metadata badges such as free/paid/tools/vision/context; paid models ask for confirmation before activation; deactivated/default-off ones drop out of the pickers). AgentRouter appears as a paid/default-off gateway provider with its own route ids. Active downloads show above the tabs. Library cloud-only results read "cloud · via key" not a "can't download" dead-end |
| `MemoryPanel` | "Loaded in memory" at the top of the My-models tab as a **compact, glanceable summary bar** (model count · GB/host-RAM + pressure bar) that **expands on click** to the detail: resident models (GB, gpu/cpu/partial badge, expiry) with unload, and a warm control (`warmModel`, keep-alive). Polls `loadedModels()` every 4s while mounted (scoped to the active tab) |
| `WorkflowsPage` | full-width workflow builder (card canvas), searchable workflow rail, collapsible run viewer, history; **✨ Build with AI** drafts a workflow from a goal (`/api/workflows/plan`) into the editor for review + Run; tool steps use `WorkflowToolFields` so built-in file tools and discovered MCP tools share one picker; uses `SubStepEditor`, `ScheduleBuilder`, `PathPicker` |
| `SubStepEditor` | edit one workflow step (incl. nested `map` sub-step) and reuses the MCP-aware workflow tool picker for nested tool steps |
| `WorkflowToolFields` | shared workflow tool-step controls: grouped built-in/MCP tool select, file-path params for built-in file tools, and JSON params for MCP tools |
| `ScheduleBuilder` | friendly schedule → cron |
| `PathPicker` | server-side filesystem picker (`/api/fs/*`) with root jumping, breadcrumbs, selection preview, and file/folder mode |
| `AgentPage` | run an agent (or the **Team** pipeline via the toggle), full-width shadcn/Tailwind compose controls, searchable grouped `ModelSelector`, built-in/MCP tool picker backed by `/api/tools`, structured live step timeline cards, approve/reject bar, workspace files, history replay, and Markdown export for the open run; renders any role sub-agent's sub-steps inline; **Attach data** (PathPicker) for the data-analysis agent and inline chart/image preview of `.png` outputs (via `/api/agent/{id}/file`) |
| `SettingsPage` | full settings page for Ollama host, encrypted cloud API-key management in a closed-by-default drawer (summary shows configured count + encryption state; opening reveals compact provider rows in a bounded scroll area for **Ollama**, **OpenRouter**, **AgentRouter**, and direct cloud providers), a closed-by-default **Remote AI Directive nodes** drawer (add a trusted node URL/token, list nodes, enable/disable, check reachability/model count, delete, refresh; tokens are write-only and encrypted by the backend), a closed-by-default **GitHub import** drawer that previews/quarantines one role or skill markdown URL before install, **Agent roles** management (installed markdown personas expand to show tools/model/source, load errors, and a closed-by-default reviewed starter roles drawer installable into `AIDIR_AGENT_ROLES_DIR`), **Agent skills** management (installed SKILL.md packs, load errors, `AIDIR_SKILLS_DIR`, reload, and a closed-by-default reviewed starter skills drawer installable into the local skill directory), and MCP server management — closed-by-default configured/recommended server drawers with list/toggle/**remove** servers plus a **Recommended servers** catalog (`api.mcpCatalog`/`mcpInstall`/`removeMcpServer`) for one-click add (inline token fields where required); key values are write-only and never echoed back |
| `RagPage` | the "Knowledge" page (`/api/rag/*` via `api.ragDocuments/ragIngest/ragSearch/ragDelete`): ingest a document from pasted text or a URL, list documents with chunk/dim counts (ingestion observability), delete, and a retrieval test box showing matched passages with their source + score (citations). The same corpus is reachable by agents via the `rag_search` tool |
| `FirstRunBanner` | top-of-app health banner: polls `api.diagnostics()`, shows each non-`ok` check (Ollama unreachable / no models / no cloud keys) with its fix; applies a `set_ollama_host` `fix_action` (Docker → `host.docker.internal`) in one click via `updateSettings`, re-checks, and refreshes models. Renders nothing when healthy; dismissible |

## Conventions
- New page = add to the `View` union + `PAGES` in `NavRail.tsx`, render it in
  `App.tsx`, give it an `api.ts` method + `types.ts` types.
- App-level navigation rails stay full-width on desktop and collapse to icon
  rails on narrower screens so the active workspace remains usable.
- Background runs (workflow/agent) use **poll-the-record** loops (see
  `WorkflowsPage.run` / `AgentPage.run`), not long-held requests.
- Prefer Tailwind/shadcn styling in component files. Use `index.css` for durable
  shared CSS such as design tokens and markdown rendering. Update this doc when
  the component set changes.
