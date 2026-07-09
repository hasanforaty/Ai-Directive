export interface Model {
  id: string
  label: string
  provider: string
  provider_label?: string
  type: 'local' | 'cloud'
  available: boolean
  /** False for embedding-only local models, which can't do chat completions.
   *  Chat/council/group/agent selectors filter these out; RAG uses them. */
  chat: boolean
  free?: boolean
  paid?: boolean
  vision?: boolean
  tools?: boolean
  context_length?: number | null
  upstream_provider?: string
  route_tags?: string[]
  remote?: boolean
  node_slug?: string
  node_name?: string
  node_model_id?: string
}

export type SourceStatus = 'streaming' | 'done' | 'error'

export interface SourceState {
  text: string
  status: SourceStatus
  role?: string   // persona name for council member seats
}

export interface CouncilState {
  phase: 'members' | 'critique' | 'judge' | 'done'
  memberOrder: string[]
  judgeId: string
  members: Record<string, SourceState>
  judge: SourceState
  persisted?: boolean // loaded from history → panel collapsed by default
}

export interface ChatAttachment {
  id: string
  server_id?: string
  name: string
  size: number
  type: string
  kind: 'image' | 'file'
  status: 'local' | 'uploading' | 'ready' | 'error'
  url?: string
  error?: string
}

export interface GroundingSource {
  kind: 'doc' | 'web' | 'memory' | 'error'
  n?: number
  title: string
  source?: string | null
  url?: string
  snippet?: string
  text?: string
  score?: number
  source_label?: string
  citation?: string
  rerank_score?: number
  id?: string
  tags?: string[]
}

export interface MemoryNote {
  id: string
  title: string
  scope: 'app' | 'project'
  project_path: string | null
  path: string
  body: string
  tags: string[]
  links: string[]
  pinned: boolean
  importance: number
  source: string | null
  source_ref: string | null
  created_at: number
  updated_at: number
  score?: number
}

export interface MemoryProposal {
  id: number
  status: 'pending' | 'applied' | 'rejected'
  operation: string
  note_id: string | null
  payload: Record<string, unknown>
  reason: string | null
  source: string | null
  source_ref: string | null
  created_at: number
  decided_at: number | null
}

export interface MemoryLinks {
  note: MemoryNote
  links: string[]
  backlinks: MemoryNote[]
  mentions: MemoryNote[]
}

export interface MemoryUsageEvent {
  id: number
  query: string
  note_ids: string[]
  scores: Record<string, number>
  scope: 'app' | 'project'
  project_path: string | null
  created_at: number
}

export interface UsageTelemetry {
  input_tokens_est: number
  output_tokens_est: number
  total_tokens_est: number
  input_tokens?: number | null
  output_tokens?: number | null
  total_tokens?: number | null
  duration_ms: number
  estimated: boolean
  usage_source?: 'provider' | 'estimate' | 'mixed'
  sources?: Record<string, {
    input_tokens?: number | null
    output_tokens?: number | null
    total_tokens?: number | null
    output_tokens_est?: number
    chars?: number
    estimated?: boolean
  }>
}

export interface ContextBudgetReport {
  phase: 'context_budget'
  model_id?: string
  window_tokens?: number
  response_reserve_tokens?: number
  budget_tokens?: number
  input_tokens_before?: number
  input_tokens_after?: number
  compacted?: boolean
  trimmed_messages?: number
  trimmed_context_chars?: number
  warnings?: string[]
  manual_compaction?: Record<string, unknown>
}

export interface CoStormScaffoldResult {
  model_id: string
  question: string
  perspective_count: number
  source_count: number
  scaffold: string
}

export interface Message {
  role: 'user' | 'assistant'
  content: string
  model_id?: string | null
  attachments?: ChatAttachment[]
  // present only on a live council turn; history renders just `content`
  council?: CouncilState
  // grounding sources (docs/web) retrieved for this answer, if any
  sources?: GroundingSource[]
  tool_calls?: ChatToolCall[]
  usage?: UsageTelemetry
  // transient: a group-chat participant that hasn't produced tokens yet
  pending?: boolean
}

export interface ChatToolCall {
  id: string
  step: number
  tool: string
  status: 'running' | 'done' | 'error'
  input?: string
  output?: string
  error?: string
}

export interface Conversation {
  id: number
  title: string
  model_id: string | null
  created_at: number
  messages?: Message[]
  system_prompt?: string | null
  temperature?: number | null
}

export interface StreamEvent {
  type: 'token' | 'done' | 'error' | 'status'
  source: string
  text: string
  data: Record<string, unknown>
}

export interface Settings {
  ollama_host: string
  ollama_reachable: boolean
  response_profile: 'balanced' | 'concise'
  providers: Record<string, ProviderKeyStatus>
  secrets_key_configured: boolean
  secrets_key_env: string
  rag_embed_model: string
  rag_rerank_model: string
  rag_context_model: string
}

export interface GatewayConnection {
  id: number
  name: string
  token_prefix: string | null
  enabled: boolean
  api_style: 'openai' | 'anthropic' | 'both' | string
  model_alias: string
  route_type: 'chat' | 'council' | 'group' | 'workflow' | 'agent' | string
  route_config: Record<string, unknown>
  limits: Record<string, unknown>
  token_configured: boolean
  created_at: number
  updated_at: number
  rotated_at: number | null
}

export interface GatewayEvent {
  id: number
  connection_id: number | null
  connection_name: string | null
  model_alias: string | null
  route_type: string | null
  status: string
  error: string | null
  latency_ms: number | null
  usage: Record<string, unknown>
  created_at: number
}

export interface GroundingVerifierSummary {
  support_level?: 'direct' | 'partial' | 'unsupported' | 'not_applicable' | string
  direct_answer_supported?: boolean
  related_info_supported?: boolean
  unsupported_claims?: string[]
  reason?: string
}

export interface GatewayTestResult {
  response: string
  usage: Record<string, unknown>
  sources: Record<string, unknown>[]
  grounding_verifier?: GroundingVerifierSummary | null
  event: GatewayEvent
}

export interface EmbedChat {
  id: number
  name: string
  public_key_prefix: string | null
  public_key_configured: boolean
  enabled: boolean
  connection_id: number
  connection_name?: string | null
  model_alias?: string | null
  route_type?: string | null
  allowed_origins: string[]
  widget_config: Record<string, unknown>
  limits: Record<string, unknown>
  key_rotated_at: number
  created_at: number
  updated_at: number
}

export interface EmbedTranscript {
  id: number
  chat_id: number
  chat_name: string | null
  connection_id: number | null
  connection_name: string | null
  origin: string | null
  session_id: string | null
  status: string
  user_message: string | null
  assistant_response: string | null
  error: string | null
  sources: Record<string, unknown>[]
  usage: Record<string, unknown>
  created_at: number
}

export interface NodeServingInfo {
  configured: boolean
  token_source: 'env' | 'encrypted' | 'locked' | 'invalid' | 'none'
  token_env: string
  token_manageable: boolean
  secrets_key_configured: boolean
  secrets_key_env: string
  node: {
    id: string
    name: string
    version: string
    protocol_version: number
  }
  request_base_url: string
  suggested_urls: string[]
  serving_warnings: string[]
  token_visible: boolean
}

export interface RemoteNode {
  id: number
  slug: string
  name: string
  base_url: string
  enabled: boolean
  token_configured: boolean
  timeout_seconds: number
  max_request_bytes: number
  last_status: string | null
  last_error: string | null
  last_checked_at: number | null
  last_latency_ms: number | null
  last_model_count: number | null
  created_at: number
  updated_at: number
}

export interface RemoteNodeEvent {
  id: number
  node_id: number | null
  node_slug: string | null
  event: string
  status: string
  error: string | null
  latency_ms: number | null
  model_count: number | null
  created_at: number
}

/** A one-click fix the UI can apply (e.g. repoint Ollama host in Docker). */
export interface DiagnosticFix {
  kind: 'set_ollama_host'
  host: string
  label: string
}

export interface DiagnosticCheck {
  id: string
  level: 'ok' | 'warn' | 'error'
  title: string
  detail: string
  fix: string | null
  fix_action: DiagnosticFix | null
}

export interface Diagnostics {
  ok: boolean
  running_in_docker: boolean
  ollama: { host: string; reachable: boolean; model_count: number }
  cloud: { available_model_count: number }
  checks: DiagnosticCheck[]
}

export interface ProviderSmokeResult {
  model_id: string
  provider: string
  checked_at: number
  ok: boolean
  category: string
  message: string
  duration_ms: number
}

export interface McpToolCall {
  id: number
  server: string
  tool: string
  mutates: boolean
  status: 'ok' | 'error' | string
  error: string | null
  input_summary: string | null
  output_summary: string | null
  created_at: number
}

export interface DevStatus {
  health: { ok: boolean; ollama_reachable: boolean }
  diagnostics: Diagnostics
  providers: Record<string, ProviderKeyStatus>
  models: {
    total: number
    available_chat: number
    by_provider: Record<string, number>
  }
  services: {
    id: string
    name: string
    level: 'ok' | 'warn' | 'error' | 'disabled'
    status: string
    detail: string
    url?: string | null
    page?: string | null
  }[]
  mcp_tool_calls: McpToolCall[]
  smoke_results: ProviderSmokeResult[]
  test_commands: { id: string; label: string; command: string }[]
}

export interface WorkflowTemplate {
  id: string
  name: string
  description: string
  steps: { type: string; label?: string; config: Record<string, unknown> }[]
}

export interface ConversationSearchHit {
  conversation_id: number
  title: string | null
  kind: string
  created_at: number
  message_id: number
  snippet: string
  rank: number
}

export interface RagDocument {
  id: number
  title: string
  source: string | null
  created_at: number
  chunks: number
  dims: number
  tags: string[]
}

export interface RagTag {
  id: number
  name: string
  documents: number
}

export interface RagHit {
  chunk_id: number
  doc_id: number
  title: string
  source: string | null
  source_label?: string
  citation?: string
  ordinal: number
  text: string
  score: number
  vector_score?: number
  lexical_score?: number
  rerank_score?: number
  match_reasons?: string[]
}

export interface RagIngestResult {
  id: number
  title: string
  chunks: number
  dims: number
  tags: string[]
  converter?: 'built-in' | 'markitdown' | string
  conversion_warning?: string
}

export interface ToolSpec {
  name: string
  description: string
  mutates: boolean
  source: 'builtin' | 'mcp'
  server: string | null
}

export interface McpServer {
  name: string
  command: string
  args: string[]
  enabled: boolean
  connected: boolean
  tool_count: number
  error: string | null
}

export interface McpCatalogEntry {
  key: string
  name: string
  description: string
  category: string
  command: string
  args: string[]
  env: string[]
  version: string | null
  homepage: string
  note: string
  installed: boolean
}

export interface AgentRole {
  name: string
  description: string
  tools: string[]
  model: string | null
  source: string | null
}

export interface AgentRolesResponse {
  roles: AgentRole[]
  errors: Record<string, string>
  roles_dir: string
}

export interface AgentRoleCatalogEntry {
  key: string
  name: string
  description: string
  category: string
  tools: string[]
  source_url: string
  license: string
  note: string
  installed: boolean
}

export interface AgentSkill {
  name: string
  description: string
  allowed_tools: string[]
  arguments: string[]
  source: string | null
}

export interface AgentSkillsResponse {
  skills: AgentSkill[]
  errors: Record<string, string>
  skills_dir: string
}

export interface AgentSkillCatalogEntry {
  key: string
  name: string
  description: string
  category: string
  allowed_tools: string[]
  arguments: string[]
  source_url: string
  license: string
  note: string
  installed: boolean
}

export type AgentImportKind = 'role' | 'skill'

export interface AgentImportPreview {
  id: string
  kind: AgentImportKind
  source_url: string
  original_url: string
  name: string
  description: string
  tools: string[]
  arguments: string[]
  model: string | null
  body_chars: number
  quarantine_path: string
  existing_source: string | null
  diff: string | null
  warnings: string[]
}

export type AgentImportInstallResult = {
  installed: boolean
  path: string
  name: string
} & Partial<AgentRolesResponse & AgentSkillsResponse>

export interface ProviderKeyStatus {
  env_name: string
  label?: string | null
  hint?: string | null
  custom?: boolean
  present: boolean
  source: 'env' | 'encrypted' | 'locked' | 'invalid' | 'keychain' | 'none'
  stored: boolean
  editable: boolean
}

export type Fit = 'ok' | 'tight' | 'over' | 'unknown'

export interface CloudModel {
  id: string
  label: string
  provider: string
  provider_label?: string
  type: string
  available: boolean
  chat: boolean
  enabled: boolean
  free?: boolean
  paid?: boolean
  vision?: boolean
  tools?: boolean
  context_length?: number | null
  upstream_provider?: string
  route_tags?: string[]
  input_modalities?: string[]
  output_modalities?: string[]
  pricing?: Record<string, string>
  default_enabled?: boolean
}

export interface LibraryModel {
  name: string
  label: string
  params: string | null
  size_gb: number | null
  min_ram_gb: number | null
  family: string | null
  tags: string[]
  description: string | null
  source: 'seed' | 'user'
  installed: boolean
  installed_size_gb: number | null
  fit: Fit
}

export interface Library {
  host_ram_gb: number
  ollama_reachable: boolean
  models: LibraryModel[]
  extra_installed: { name: string; installed_size_gb: number }[]
  families: string[]
  tags: string[]
}

export interface LoadedModel {
  name: string
  size_gb: number
  size_vram_gb: number
  placement: 'gpu' | 'cpu' | 'partial'
  expires_at: string | null
}

export interface SearchResult {
  name: string
  label: string
  description: string
  tags: string[]
  family: string | null
  pulls: number | null
  cloud?: boolean // runs on Ollama Cloud — no local file to download
}

export interface HfRepo {
  repo: string
  label: string
  owner: string
  publisher: 'official' | 'trusted' | null // provenance: model author / known quanter / unknown
  downloads: number
  likes: number
  gated: boolean // needs auth to download
}

export interface HfFile {
  filename: string
  path: string
  size_bytes: number
  size_gb: number
  quant: string | null
  is_mmproj: boolean // vision projector — pair it with a model file
  recommended: boolean
  url: string
}

export interface PullEvent {
  type: 'progress' | 'done' | 'error'
  status?: string
  completed?: number
  total?: number
  digest?: string
  text?: string
}

export interface FsEntry {
  name: string
  path: string
  is_dir: boolean
  ext: string
  size: number | null
}

export interface FsListing {
  path: string
  parent: string | null
  entries: FsEntry[]
}

export interface FsRoot {
  label: string
  path: string
}

export interface SavedSchema {
  id: number
  name: string
  schema: Record<string, unknown>
}

export interface WorkflowStep {
  type: 'ai' | 'council' | 'code' | 'tool' | 'map' | 'loop'
  label?: string | null
  config: Record<string, unknown>
  input_schema?: Record<string, unknown> | null
  output_schema?: Record<string, unknown> | null
}

export interface WorkflowSafety {
  sandbox_code_step_enabled: boolean
  sandbox_available: boolean
  code_steps_sandboxed: boolean
  generated_code_requires_approval: boolean
}

export interface Workflow {
  id: number
  name: string
  schedule: string | null
  steps: WorkflowStep[]
  created_at?: number
}

export interface RunStep {
  label: string
  type: string
  input: unknown
  output?: unknown
  error?: string
  status?: 'running' | 'done' | 'error'
  started_at?: number
  duration?: number
  usage?: UsageTelemetry
}

export interface WorkflowRun {
  id: number
  status: string
  error: string | null
  started_at?: number
  finished_at?: number | null
  log?: RunStep[]
  usage?: UsageTelemetry
}

export interface AgentStep {
  step: number
  thought: string
  action: string
  action_input: Record<string, unknown>
  observation?: unknown
  status: 'running' | 'done' | 'error'
  usage?: UsageTelemetry
}

// --- voice (text-to-speech) ---
export interface TtsVoice {
  id: string          // 'preset:<speaker>' | 'designed:<id>' | 'cloned:<id>'
  label: string
  kind: string        // 'preset' | 'designed' | 'cloned'
  instruct?: string | null   // designed: the voice description
  seed?: number | null       // optional fixed seed
  sensitive?: boolean        // cloned voices — never exported over the API
}

export interface TtsStatus {
  enabled: boolean
  reachable: boolean
  backend: string
  base: string
  node_installed: boolean
  voices: TtsVoice[]
}

export interface TtsJob {
  id: string
  status: 'pending' | 'running' | 'done' | 'error'
  voice: string | null
  seed: number | null   // echoed effective seed (null when unused/unsupported)
  error: string | null
  audio_url: string | null
}

export interface VoiceModel {
  repo: string
  label: string
  size_gb: number
  feature: string
  required?: boolean
  installed: boolean
  size_bytes: number
  downloading: boolean
}

export interface VoiceModelsResponse {
  available: boolean       // false when ComfyUI models dir isn't locally manageable
  root: string | null
  models: VoiceModel[]
}

export interface VoiceModelJob {
  id: string
  repo: string
  status: 'pending' | 'running' | 'done' | 'error'
  error: string | null
  downloaded_bytes: number
}

export interface AgentSession {
  id: number
  goal: string
  model_id: string
  mode: string
  workspace?: string | null
  status: string
  answer?: string | null
  error?: string | null
  started_at?: number
  finished_at?: number | null
  steps?: AgentStep[]
  usage?: UsageTelemetry
}
