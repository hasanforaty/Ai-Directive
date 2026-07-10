<!-- AI-DOC
covers: frontend/src/**
directive: If you add a page/component, change the API client, the shared types,
           or the app's state/navigation model, update this file in the same
           change. Keep the component table accurate.
last-verified: 2026-07-10
-->

# Frontend

React + Vite + TypeScript, no router — a single `App.tsx` with a left **NavRail**
that switches a `view`. Non-chat pages (Models, Workflows, Agent, Compare,
Research, Knowledge, Memory, Dev, Settings) are `React.lazy` code-split chunks
loaded on first visit behind one `Suspense` fallback, so the initial bundle is
the chat workspace only. The Vite dev server proxies `/api` to FastAPI (:8000 by
default, or `AIDIR_BACKEND_PROXY` for isolated worktree testing), so the browser
talks to one origin.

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
  Compare / Models / Workflows / Agent / Knowledge / Dev pages directly, else the chat workspace.
  Chat/Council/Group share a compact composer **Tools** popover for Docs/Web
  grounding (`useDocs`/`useWeb`), exact URL Web Fetch (`fetchUrls`), chat memory
  controls (`memoryMode` / `memoryTurns`), context compaction controls
  (`compactNext` / `compactModel`), and an Agentic tools drill-in. Single Chat
  exposes the only active agentic mode today: a read-only tool loop with a max
  step control; Fusion, Advisor, and Subagent are shown as planned/disabled
  contracts. It is disabled outside single-chat mode. Knowledge, Web Fetch, Chat
  memory, Context compacting, and Agentic tools use drill-in rows in the popover;
  compacting model selection uses the shared searchable `ModelSelector` instead
  of a free-text input. When the read-only tool loop is on, the Agentic tools
  drill-in also fetches `GET /api/tools` (`api.tools()`) and, if at least one
  registered read-only MCP tool exists, renders a flat checklist of them
  (`server → tool`, all checked by default) below the max-steps control so the
  user can narrow which MCP tools the turn may call; nothing renders if no
  read-only MCP tools are registered. The checklist selection is ephemeral React
  state (`mcpToolSelection`, ready to reduce back to "all" — sent as
  `undefined` — once every available tool is checked again). These values are
  passed to `streamChat` as `use_docs`/`use_web`/`fetch_urls`,
  `memory_mode`/`memory_turns`, and `compact_now`/`compact_model`, plus
  `tool_calling`, `tool_mode:"read_only"`, `tool_calling_max_steps`, and
  `mcp_tools` (an explicit checked-subset array, or omitted for "all") when
  available; memory preferences are stored in `localStorage`.
  The `status {phase:"sources"}` event is captured onto the assistant message's
  `sources` for the `SourcesStrip` (or onto every Group participant reply for
  that room round). `status {phase:"tool_calls"}` updates the assistant
  `tool_calls` trace, which `ChatView` renders below the assistant bubble with
  compact running/done/error tool cards. While a turn is streaming, composer
  submissions append to an
  editable FIFO queue that auto-sends one message at a time after each turn.
  Reopened conversations can also receive persisted assistant messages with
  `pending:true` from `/api/conversations/{cid}` when the backend is still
  finishing a chat run after navigation away. Live stream callbacks are guarded
  by a per-run id plus current view/conversation checks, so a background update
  from an older chat cannot switch the visible page or overwrite another active
  conversation; if the user navigates away, the backend-persisted result is
  picked up only when that conversation is opened/refreshed again.
- **`api.ts`** — the single API client. Plain `fetch` wrappers returning typed
  data, developer status/provider-smoke methods (`devStatus`, `providerSmoke`),
  MCP server/tool management (`mcpServers`, `setMcpServer`, `refreshMcp`,
  trust-confirmed disabled catalog installs via `mcpInstall`, `tools`), agent-role catalog management (`agentRoles`, `agentRoleCatalog`,
  `installAgentRole`), agent-skill management (`agentSkills`,
  `reloadAgentSkills`, `agentSkillCatalog`, `installAgentSkill`), quarantined
  GitHub role/skill imports (`previewAgentImport`, `installAgentImport`),
  custom cloud-provider profile import/delete (`installProviderProfile`,
  `deleteProviderProfile`), remote AI Directive node registry management (`remoteNodes`,
  `nodeServing`, `rotateNodeServingToken`, `deleteNodeServingToken`,
  `createRemoteNode`, `updateRemoteNode`, `checkRemoteNode`,
  `deleteRemoteNode`), embedded website chat management (`embedChats`,
  `createEmbedChat`, `updateEmbedChat`, `rotateEmbedChatKey`,
  `deleteEmbedChat`), chat attachment
  upload (`uploadChatAttachment`), plus SSE helpers:
  `streamChat` (persisted chat turns; accepts an optional `AbortSignal` so the
  composer's Stop button can abort the stream — the partial answer stays in
  the transcript and the abort is not rendered as an error),
  `streamComplete` (stateless Compare/CLI
  completions with optional grounding), and `streamSSE` (model pulls, file imports, and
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
| `NavRail` | left nav; defines the `View` union (chat/council/group/compare/research/agent/workflows/knowledge/memory/models/voices/dev/settings) |
| `ChatView` | the message thread + composer; renders streamed turns in a navigable transcript with a dedicated visually hidden polite status region for coarse updates (ready/generating/queued/complete/error) so token streaming does not re-announce every text change, keeps streaming scroll stable, shows a quiet text-only empty state before the first message, groups multi-participant replies into Group room rounds with every speaker visible by default plus an optional Compare view, uploads local attachment drafts (paperclip, drag/drop, removable chips, size checks, uploading/error states, optimistic message previews), uses served attachment URLs for reloadable image previews, renders the composer Tools control, reflows composer controls into a no-overflow two-row mobile layout, lets users queue/edit/cancel multiple messages while a response streams, shows a destructive Stop button while streaming (aborts the SSE fetch via `onStop`, keeping the partial answer), surfaces a "model may be loading" hint when streaming has produced no assistant text after 5 s, warns when an image is attached while the selected model lacks the vision tag (`modelSupportsVision`), offers a Regenerate control under the last assistant answer (rewinds to the last user turn and replaces the answer via `regenerate:true`; hidden for group chat), offers an Edit control under the last user message when idle (pencil ghost button matching Regenerate; turns the bubble into a Textarea with Save/Cancel — Enter saves, Escape cancels — and Save reruns the turn through `onEditLast`, which App sends as `edit_last:true`; v1 edits text only so attachments on the edited turn are dropped; hidden for group chat and while streaming), exports the conversation to Markdown, and passes assistant grounding/memory sources into rendered Markdown so inline `[n]`/`[M1]` citation controls can show hover/focus details while the existing source chips plus usage chips (provider exact when available, estimate otherwise) remain under assistant answers plus a compact conversation usage aggregate. The Chat header adds a **Persona** popover (per-conversation system prompt + temperature via `api.updateConversation`; disabled until the conversation exists). The Council header adds a **Personas** popover assigning an installed agent role per member seat (sent as `member_roles`; the persona name renders as a badge on that member's council panel). Chat/Council headers order controls as "who answers" first, then "how they answer": Chat shows model then Single/Solo/Self-Refine; Council shows members/judge then Council/Debate. Streamed `error` events render as visible assistant error bubbles even in Council/Debate mode, so grounding failures do not disappear into the panel reducer |
| `ReadAloudButton` | "Read aloud" under each completed assistant message. A separate **voice** modality (audio out), off the SSE token contract: gated on `GET /api/tts/status` (renders nothing unless voice is enabled), synthesizes via `POST /api/tts`, polls the job, and plays the returned audio. Optional voice `<select>` (presets + saved designed voices, persisted in `localStorage`) and a best-effort `seed` echo. See docs/backend/tts.md |
| `VoicesPage` | the "Voices" page (`api.ttsStatus/ttsVoices/ttsCreateVoice/ttsCloneVoice/ttsDeleteVoice/ttsStart/ttsJob`): shows sidecar status (backend/base, reachable, node installed), **designs** voices (name + description + optional seed → `POST /api/tts/voices`) and **clones** voices (reference-audio upload + transcript + **consent checkbox** → `POST /api/tts/voices/clone`; cloned voices show a `sensitive` badge), lists presets (read-only, from the node) and saved designed/cloned voices with per-voice **preview** (synthesizes a sample line) and delete. Renders an opt-in notice when voice is disabled. Hosts `VoiceModelsPanel` (`api.ttsModels/ttsModelDownload/ttsModelJob/ttsModelRemove`) — download/remove the Qwen3-TTS models with install badges + live progress, or an opt-in notice when ComfyUI's models dir isn't locally manageable |
| `ConversationList` | per-page history sidebar (new / search / select / delete). Rows show a relative timestamp (now/5m/3h/2d, else a date). The search box filters titles instantly and, after a 300 ms debounce, shows kind-scoped server FTS content hits with snippets under an "In messages" heading (`api.searchConversations`) |
| `ModelSelector` | reusable searchable grouped model picker for chat contexts: clipped popover trigger, Local/Cloud filter chips, route filters (Any route, Free/local, Direct, Gateway, Tools, Vision, High ctx), provider chips with counts, selected-outside-filters notice, compact provider sections with an internal scroll area, listbox-style keyboard navigation from the search field or active row (Arrow/Home/End movement, Enter select/toggle, Escape close for popovers), visible focus rings, disabled unavailable cloud rows skipped by keyboard selection, reduced-motion popover animation guard, route detail labels, decision badges, and capability badges. Gateway duplicates stay separate rows, e.g. direct Anthropic vs OpenRouter vs imported AgentRouter profile routes for the same Claude family, because billing/routing differ |
| `ParticipantPicker` | shared dialog for choosing Council panel / Group room members — a header button shows a summary ("Members (3) · judge …") and reuses `ModelSelector`'s searchable grouped multi-list; Council also picks the judge with the same searchable single-model selector. Replaces the old inline CouncilControls/GroupControls |
| `ComparePage` | side-by-side model comparison workspace: uses `ModelMultiList` with the same local/cloud/route/provider filters, runs the same prompt against selected models in parallel through `api.streamComplete`, supports Knowledge/Memory/Web Search/Web Fetch grounding with optional Knowledge tag scopes and exact fetch URLs, streams each answer into its own result card, shows source chips + usage chips per model, and exports the comparison to Markdown |
| `ResearchPage` | Co-STORM scaffold workspace backed by `api.coStormScaffold` (`POST /api/research/co-storm`): model picker, research question, one-source-note-per-line input, bounded expert-perspective count, run/export actions, and Markdown rendering of the scaffold result |
| `CouncilMessage` | render a council/debate turn with judge output plus branch/compare controls for member answers; debate critique status is folded into member panels before the judge verdict |
| `Markdown` | render assistant markdown / code blocks, including copyable highlighted code blocks, inert markdown images (no automatic remote image loads), safe external links, and optional inline `[n]` citation controls backed by `GroundingSource[]`; matching citations open fixed-position hover/focus details without layout shift, while unmatched markers render as inert badges. Wrapped in `React.memo` so finished messages (stable `text`/`sources` props) skip re-parsing during token streaming; `App.tsx` additionally coalesces token-driven transcript paints to ~20 fps via `throttledPaint` (structural events flush immediately) |
| `Collapsible` | shared show/hide wrapper |
| `ModelsPage` | the full-width "Add AI" page, organized into **tabs** (`@/components/ui/tabs`): **My models** (a compact `MemoryPanel` summary bar at the top, then the installed grid + filters), **Add** (library search/Popular in a bounded scrollable panel with sticky header + **Clear**; import/Hugging-Face download behind an **Advanced** collapse), and **Cloud** (shown only when a cloud key is set — every keyed provider's cloud models **grouped by provider** with a top provider-chip filter row showing per-provider counts/active counts, search/free-paid/capability filters, Clear, per-model activate/deactivate toggles, no download, route labels, decision badges such as direct/gateway/hosted, and metadata badges such as free/paid/tools/vision/context; paid models ask for confirmation before activation; deactivated/default-off rows mute their text/metadata but keep the activation switch high-contrast, and drop out of the pickers). Imported provider profiles such as AgentRouter appear as paid/default-off gateway providers with their own route ids and can be selected directly from the provider-chip row without scrolling through other gateways. Active downloads show above the tabs. Library cloud-only results read "cloud · via key" not a "can't download" dead-end |
| `MemoryPanel` | "Loaded in memory" at the top of the My-models tab as a **compact, glanceable summary bar** (model count · GB/host-RAM + pressure bar) that wraps safely on mobile with the pressure bar on its own row and **expands on click** to the detail: resident models (GB, gpu/cpu/partial badge, expiry) with unload, and a warm control (`warmModel`, keep-alive) that stacks on narrow screens. Polls `loadedModels()` every 4s while mounted (scoped to the active tab), skipping ticks while the tab is hidden and refreshing on `visibilitychange`; the Workflows run timer tick pauses the same way |
| `WorkflowsPage` | full-width workflow builder (card canvas), searchable workflow rail, collapsible run viewer, history with run-level and model-step usage chips; **✨ Build with AI** drafts a workflow from a goal (`/api/workflows/plan`) into the editor for review + Run, preserving generated top-level input/output schemas; reads `/api/workflows/safety` and shows sandbox/generated-code status, blocking AI-planned Python unless the sandbox is active or the user explicitly allows host execution for that run; tool steps use `WorkflowToolFields` so built-in file tools and discovered MCP tools share one picker; uses `SubStepEditor`, `ScheduleBuilder`, `PathPicker`. A Templates section in the sidebar lists curated starters with one-click install (`api.workflowTemplates`/`installWorkflowTemplate`), opening the installed copy for editing |
| `SubStepEditor` | edit one workflow step (incl. nested `map` sub-step), including optional item input/output schemas, and reuses the MCP-aware workflow tool picker for nested tool steps |
| `WorkflowToolFields` | shared workflow tool-step controls: grouped built-in/MCP tool select with Radix keyboard behavior and a reduced-motion animation guard, file-path params for built-in file tools, and JSON params for MCP tools |
| `ScheduleBuilder` | friendly schedule → cron |
| `PathPicker` | server-side filesystem picker (`/api/fs/*`) with root jumping, breadcrumbs, selection preview, and file/folder mode |
| `AgentPage` | run an agent (or the **Team** pipeline via the toggle), full-width shadcn/Tailwind compose controls, searchable grouped `ModelSelector`, built-in/MCP tool picker backed by `/api/tools`, structured live step timeline cards with estimated usage chips, run-level usage summary, approve/reject bar, workspace files, history replay, and Markdown export for the open run; renders any role sub-agent's sub-steps inline; **Attach data** (PathPicker) for the data-analysis agent and inline chart/image preview of `.png` outputs (via `/api/agent/{id}/file`) |
| `SettingsPage` | full settings workspace with an internal section rail (Models & keys, API gateway, Embed chats, Remote nodes, GitHub import, Agent roles, Agent skills, MCP servers) so only one settings area is shown at a time. Primary section content is visible directly (gateway routes, embedded website widgets, remote nodes, installed roles/skills, configured MCP servers); only secondary catalogs/import/add panels stay collapsed. It covers Ollama host, response profile (`balanced`/`concise` for chat + CLI-style completions), encrypted cloud API-key management, custom OpenAI-compatible provider JSON import/delete, Connection Control gateway routes (create route with API-style/type selectors, model/member/workflow pickers, local alias validation with one-click safe alias suggestions from selected provider ids, owner route directive, document/memory/web context controls, image/document **input toggles** (`allow_images` for vision models, `allow_files` for server-side document text extraction), configurable Off/Auto/Strict answer verification with a selectable verifier model for document routes, labeled safety-limit fields, generated JSON preview, one-time token display, compact expandable configured-route rows with editable verifier controls, enable/disable, rotate/delete token, copy OpenAI curl snippet, test route with direct/partial/unsupported/not-applicable grounding-verifier badges, and inspect redacted recent events with the same verifier badges), embedded website chats (choose a gateway route, set allowed origins/title/welcome/widget directive/theme controls/request and per-minute rate limits, optionally retain bounded local transcripts with row/storage caps, create a one-time `embed_...` key, copy the full widget script snippet in preview blocks that wrap instead of breaking layout, open a local widget test page that accepts a snippet/key, compact expandable widget rows, load/clear retained transcripts, enable/disable, rotate/delete), remote AI Directive nodes (share this computer with LAN URL candidates, serving warnings, and Settings-managed serving-token generation; add URL/token/timeout/request-limit for other nodes, rotate token, check reachability/model count/latency, enable/disable, delete, and inspect recent safe audit events), GitHub role/skill imports, expanded reviewed role/skill catalogs, and MCP server/catalog management. Catalog MCP installs require a trust checkbox, are added disabled, configured MCP rows show read-only/mutating tool counts plus expanded per-tool safety labels, and enabling a server confirms host-code execution with extra warning text when mutating tools are registered; saved key/token values are write-only and never echoed back except the one-time generated serving/gateway/embed/node tokens |
| `RagPage` | the "Knowledge" page (`/api/rag/*` via `api.ragDocuments/ragTags/ragIngest/ragIngestFile/ragSearch/ragSetDocumentTags/ragDelete/ragReindex/updateRagSettings`): a Retrieval-settings card edits the runtime RAG models (embedding/reranker/chunk-context) through `PUT /api/settings`, shows a stale-documents badge after an embed-model switch, and offers one-click reindex; ingest a document from pasted text, an uploaded file, or a URL; supported files are text-like formats plus PDF/DOCX/XLSX and default to the filename stem as title. File uploads and URL ingestion can prefer the enabled MarkItDown MCP converter and fall back to built-in extraction/fetching with a visible toast warning; URLs still pass through the backend SSRF-safe fetch before MarkItDown is called. Ingest can assign comma-separated normalized tags, existing documents can be retagged, and the retrieval test box can be limited to tags. Empty ingest/search actions are disabled instead of silently no-oping. Lists documents with tag badges, chunk/dim counts (ingestion observability), delete, and matched passages with source/citation labels, exact-match reason badges (`title`, `file`, `exact text`, `title/file terms`), full-text hover titles, vector/lexical/rerank signal chips, and diversity reranking so one long document does not hide other relevant sources. Pasted text titles are optional; when blank, the backend uses the first non-empty line. The chat composer Tools popover has a Knowledge toggle plus drill-in tag selector, Web Fetch has its own exact-URL drill-in, and the same corpus is reachable by agents via the tag-aware `rag_search` tool |
| `MemoryPage` | the "Memory" page (`/api/memory/*` via `api.memoryNotes/createMemoryNote/updateMemoryNote/deleteMemoryNote/searchMemory/createMemoryProposals/memoryProposals/applyMemoryProposal/rejectMemoryProposal`): lists local file-backed Second Mind notes, creates/edits notes with comma-separated tags, pins/unpins, filters locally, exports visible notes to Markdown, shows app/project scope/path indicators, deletes notes, and reviews pending memory proposals with Apply/Reject. The review queue includes an extraction panel: explicit mode creates proposals from `remember:` lines without a model call, while assisted mode requires selecting a model with the shared `ModelSelector` and proposes reviewed add/update/delete rows from pasted completed text. Backend memory APIs also expose note backlinks/mentions and recall usage events for graph/usage UI follow-up. The chat composer Tools popover has a separate Second Mind toggle; memory recall is explicit and independent from chat-history memory size |
| `DevPage` | developer status workspace (`/api/dev/status`, `/api/dev/provider-smoke`): service health cards for backend/Ollama/SearXNG/SQLite/sandbox/MCP/remote nodes/cloud keys with links when available, model counts by provider, diagnostics, local test commands, recent MCP tool-call audit summaries with redacted input/output previews and expandable full redacted detail, recent provider-smoke results, MCP scan error/warning counts surfaced in the MCP service row, and an opt-in selected-model smoke check with a paid-route checkbox |
| `FirstRunBanner` | top-of-app health banner: fetches `api.diagnostics()` on mount and re-checks on `visibilitychange` so a stale warning heals itself; shows each non-`ok` check (Ollama unreachable / no models / no cloud keys) with its fix; applies a `set_ollama_host` `fix_action` (Docker → `host.docker.internal`) in one click via `updateSettings`, re-checks, and refreshes models. Renders nothing when healthy; dismissible |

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
