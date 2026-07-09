import type { AgentImportInstallResult, AgentImportKind, AgentImportPreview, AgentRoleCatalogEntry, AgentRolesResponse, AgentSession, AgentSkillCatalogEntry, AgentSkillsResponse, ChatAttachment, CloudModel, CoStormScaffoldResult, Conversation, ConversationSearchHit, DevStatus, Diagnostics, EmbedChat, EmbedTranscript, FsListing, FsRoot, GatewayConnection, GatewayEvent, GatewayTestResult, HfFile, HfRepo, Library, LibraryModel, LoadedModel, McpCatalogEntry, McpServer, MemoryLinks, MemoryNote, MemoryProposal, MemoryUsageEvent, Model, NodeServingInfo, ProviderSmokeResult, PullEvent, RagDocument, RagHit, RagIngestResult, RagTag, RemoteNode, RemoteNodeEvent, SavedSchema, SearchResult, Settings, StreamEvent, ToolSpec, TtsJob, TtsStatus, TtsVoice, VoiceModelJob, VoiceModelsResponse, Workflow, WorkflowRun, WorkflowSafety, WorkflowStep, WorkflowTemplate } from './types'

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json() as { detail?: string | { msg?: string }[] }
      if (typeof body.detail === 'string') detail = body.detail
      else if (Array.isArray(body.detail) && body.detail[0]?.msg) detail = body.detail[0].msg
    } catch {
      // Keep the status text when the response is not JSON.
    }
    throw new Error(`${res.status} ${detail}`)
  }
  return res.json() as Promise<T>
}

/** POST a JSON body and invoke onEvent for each `data: …` SSE frame. */
async function streamSSE(
  url: string,
  body: unknown,
  onEvent: (ev: PullEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) throw new Error(`request failed: ${res.status}`)
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let idx: number
    while ((idx = buffer.indexOf('\n\n')) >= 0) {
      const frame = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)
      if (frame.startsWith('data: ')) onEvent(JSON.parse(frame.slice(6)) as PullEvent)
    }
  }
}

export const api = {
  async models(): Promise<Model[]> {
    return (await json<{ models: Model[] }>(await fetch('/api/models'))).models
  },

  async cloudModels(): Promise<CloudModel[]> {
    return (await json<{ models: CloudModel[] }>(await fetch('/api/models/cloud'))).models
  },

  async setCloudModel(id: string, enabled: boolean): Promise<void> {
    await json<{ ok: boolean }>(await fetch('/api/models/cloud', {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ id, enabled }),
    }))
  },

  async diagnostics(): Promise<Diagnostics> {
    return json<Diagnostics>(await fetch('/api/diagnostics'))
  },

  async devStatus(): Promise<DevStatus> {
    return json<DevStatus>(await fetch('/api/dev/status'))
  },

  async providerSmoke(model_id: string, allow_paid = false, timeout_seconds = 20): Promise<ProviderSmokeResult> {
    return json<ProviderSmokeResult>(await fetch('/api/dev/provider-smoke', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ model_id, allow_paid, timeout_seconds }),
    }))
  },

  async workflowTemplates(): Promise<WorkflowTemplate[]> {
    return (await json<{ templates: WorkflowTemplate[] }>(await fetch('/api/workflows/templates'))).templates
  },

  async installWorkflowTemplate(id: string): Promise<Workflow> {
    return json<Workflow>(await fetch(`/api/workflows/templates/${encodeURIComponent(id)}/install`, { method: 'POST' }))
  },

  /** Set/clear the per-conversation system prompt and temperature. */
  async updateConversation(cid: number, fields: { system_prompt?: string | null; temperature?: number | null }): Promise<Conversation> {
    return json<Conversation>(await fetch(`/api/conversations/${cid}`, {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(fields),
    }))
  },

  /** Full-text search across message content, best-matching conversations first. */
  async searchConversations(q: string, kind?: string): Promise<ConversationSearchHit[]> {
    const params = new URLSearchParams({ q })
    if (kind) params.set('kind', kind)
    return (await json<{ results: ConversationSearchHit[] }>(
      await fetch(`/api/conversations/search?${params}`),
    )).results
  },

  async ragDocuments(): Promise<{ documents: RagDocument[]; stale_documents: number }> {
    return json<{ documents: RagDocument[]; stale_documents: number }>(await fetch('/api/rag/documents'))
  },

  async ragReindex(): Promise<{ documents: number; reindexed: number; scheme: string }> {
    return json(await fetch('/api/rag/reindex', { method: 'POST' }))
  },

  /** Update the runtime RAG model settings ('' clears back to the env default). */
  async updateRagSettings(fields: { rag_embed_model?: string; rag_rerank_model?: string; rag_context_model?: string }): Promise<Settings> {
    return json<Settings>(await fetch('/api/settings', {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(fields),
    }))
  },

  async ragTags(): Promise<RagTag[]> {
    return (await json<{ tags: RagTag[] }>(await fetch('/api/rag/tags'))).tags
  },

  async ragIngest(body: { title?: string; text?: string; url?: string; tags?: string[]; converter?: 'built-in' | 'markitdown' }): Promise<RagIngestResult> {
    return json<RagIngestResult>(await fetch('/api/rag/documents', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },

  async ragIngestFile(file: File, title?: string, tags?: string[], converter?: 'built-in' | 'markitdown'): Promise<RagIngestResult> {
    const body = new FormData()
    body.append('file', file)
    if (title?.trim()) body.append('title', title.trim())
    if (tags?.length) body.append('tags', tags.join(','))
    if (converter) body.append('converter', converter)
    return json<RagIngestResult>(await fetch('/api/rag/files', { method: 'POST', body }))
  },

  async ragSearch(query: string, k?: number, tags?: string[]): Promise<RagHit[]> {
    return (await json<{ results: RagHit[] }>(await fetch('/api/rag/search', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query, k, tags }),
    }))).results
  },

  async ragSetDocumentTags(id: number, tags: string[]): Promise<string[]> {
    return (await json<{ tags: string[] }>(await fetch(`/api/rag/documents/${id}/tags`, {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ tags }),
    }))).tags
  },

  async ragDelete(id: number): Promise<void> {
    await json<{ ok: boolean }>(await fetch(`/api/rag/documents/${id}`, { method: 'DELETE' }))
  },

  async memoryNotes(): Promise<MemoryNote[]> {
    return (await json<{ notes: MemoryNote[] }>(await fetch('/api/memory/notes'))).notes
  },

  async createMemoryNote(body: Partial<MemoryNote> & { title: string; body: string }): Promise<MemoryNote> {
    return (await json<{ note: MemoryNote }>(await fetch('/api/memory/notes', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))).note
  },

  async updateMemoryNote(id: string, body: Partial<MemoryNote> & { title: string; body: string }): Promise<MemoryNote> {
    return (await json<{ note: MemoryNote }>(await fetch(`/api/memory/notes/${encodeURIComponent(id)}`, {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))).note
  },

  async deleteMemoryNote(id: string): Promise<void> {
    await json<{ ok: boolean }>(await fetch(`/api/memory/notes/${encodeURIComponent(id)}`, { method: 'DELETE' }))
  },

  async memoryLinks(id: string): Promise<MemoryLinks> {
    return json<MemoryLinks>(await fetch(`/api/memory/notes/${encodeURIComponent(id)}/links`))
  },

  async memoryUsage(id: string): Promise<MemoryUsageEvent[]> {
    return (await json<{ events: MemoryUsageEvent[] }>(
      await fetch(`/api/memory/notes/${encodeURIComponent(id)}/usage`),
    )).events
  },

  async searchMemory(query: string, tags?: string[]): Promise<MemoryNote[]> {
    return (await json<{ results: MemoryNote[] }>(await fetch('/api/memory/search', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ query, tags }),
    }))).results
  },

  async memoryProposals(): Promise<MemoryProposal[]> {
    return (await json<{ proposals: MemoryProposal[] }>(await fetch('/api/memory/proposals'))).proposals
  },

  async createMemoryProposals(body: { text: string; tags?: string[]; source?: string; source_ref?: string; mode?: 'explicit' | 'assisted'; model_id?: string }): Promise<MemoryProposal[]> {
    return (await json<{ proposals: MemoryProposal[] }>(await fetch('/api/memory/proposals', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))).proposals
  },

  async applyMemoryProposal(id: number): Promise<{ proposal: MemoryProposal; note: MemoryNote | null }> {
    return json<{ proposal: MemoryProposal; note: MemoryNote | null }>(await fetch(`/api/memory/proposals/${id}/apply`, { method: 'POST' }))
  },

  async rejectMemoryProposal(id: number): Promise<MemoryProposal> {
    return (await json<{ proposal: MemoryProposal }>(await fetch(`/api/memory/proposals/${id}/reject`, { method: 'POST' }))).proposal
  },

  async tools(): Promise<ToolSpec[]> {
    return (await json<{ tools: ToolSpec[] }>(await fetch('/api/tools'))).tools
  },

  async coStormScaffold(body: {
    model_id: string
    question: string
    sources?: string[]
    perspective_count?: number
  }): Promise<CoStormScaffoldResult> {
    return (await json<{ result: CoStormScaffoldResult }>(await fetch('/api/research/co-storm', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    }))).result
  },

  async agentRoles(): Promise<AgentRolesResponse> {
    return json<AgentRolesResponse>(await fetch('/api/agent/roles'))
  },

  async agentRoleCatalog(): Promise<AgentRoleCatalogEntry[]> {
    return (await json<{ entries: AgentRoleCatalogEntry[] }>(await fetch('/api/agent/roles/catalog'))).entries
  },

  async installAgentRole(key: string): Promise<AgentRolesResponse> {
    return json<AgentRolesResponse>(await fetch('/api/agent/roles/install', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ key }),
    }))
  },

  async agentSkills(): Promise<AgentSkillsResponse> {
    return json<AgentSkillsResponse>(await fetch('/api/agent/skills'))
  },

  async reloadAgentSkills(): Promise<AgentSkillsResponse> {
    return json<AgentSkillsResponse>(await fetch('/api/agent/skills/reload', { method: 'POST' }))
  },

  async agentSkillCatalog(): Promise<AgentSkillCatalogEntry[]> {
    return (await json<{ entries: AgentSkillCatalogEntry[] }>(await fetch('/api/agent/skills/catalog'))).entries
  },

  async installAgentSkill(key: string): Promise<AgentSkillsResponse> {
    return json<AgentSkillsResponse>(await fetch('/api/agent/skills/install', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ key }),
    }))
  },

  async previewAgentImport(kind: AgentImportKind, url: string): Promise<AgentImportPreview> {
    return json<AgentImportPreview>(await fetch('/api/agent/imports/preview', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ kind, url }),
    }))
  },

  async installAgentImport(kind: AgentImportKind, candidate_id: string): Promise<AgentImportInstallResult> {
    return json<AgentImportInstallResult>(await fetch('/api/agent/imports/install', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ kind, candidate_id }),
    }))
  },

  async mcpServers(): Promise<McpServer[]> {
    return (await json<{ servers: McpServer[] }>(await fetch('/api/mcp/servers'))).servers
  },

  async setMcpServer(name: string, enabled: boolean): Promise<McpServer> {
    return json<McpServer>(
      await fetch(`/api/mcp/servers/${encodeURIComponent(name)}`, {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ enabled }),
      }),
    )
  },

  async refreshMcp(): Promise<{ servers: McpServer[]; total_tools: number }> {
    return json<{ servers: McpServer[]; total_tools: number }>(await fetch('/api/mcp/refresh', { method: 'POST' }))
  },

  async mcpCatalog(): Promise<McpCatalogEntry[]> {
    return (await json<{ entries: McpCatalogEntry[] }>(await fetch('/api/mcp/catalog'))).entries
  },

  async mcpInstall(key: string, env?: Record<string, string>, trust_confirmed = false): Promise<{ servers: McpServer[]; total_tools: number }> {
    return json<{ servers: McpServer[]; total_tools: number }>(await fetch('/api/mcp/install', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ key, env, trust_confirmed }),
    }))
  },

  async removeMcpServer(name: string): Promise<{ servers: McpServer[]; total_tools: number }> {
    return json<{ servers: McpServer[]; total_tools: number }>(
      await fetch(`/api/mcp/servers/${encodeURIComponent(name)}`, { method: 'DELETE' }))
  },

  async conversations(kind?: string): Promise<Conversation[]> {
    const q = kind ? `?kind=${encodeURIComponent(kind)}` : ''
    return (await json<{ conversations: Conversation[] }>(await fetch(`/api/conversations${q}`)))
      .conversations
  },

  async conversation(id: number): Promise<Conversation> {
    return json<Conversation>(await fetch(`/api/conversations/${id}`))
  },

  async createConversation(model_id: string | null, kind = 'chat'): Promise<Conversation> {
    return json<Conversation>(
      await fetch('/api/conversations', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ model_id, kind }),
      }),
    )
  },

  async deleteConversation(id: number): Promise<void> {
    await fetch(`/api/conversations/${id}`, { method: 'DELETE' })
  },

  async library(): Promise<Library> {
    return json<Library>(await fetch('/api/library'))
  },

  async removeModel(name: string): Promise<void> {
    await fetch('/api/models/remove', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name }),
    })
  },

  // --- model memory manager (warm/unload) ---
  async loadedModels(): Promise<LoadedModel[]> {
    return (await json<{ models: LoadedModel[] }>(await fetch('/api/models/loaded'))).models
  },
  async warmModel(name: string, keep_alive: string | number): Promise<void> {
    await fetch('/api/models/load', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name, keep_alive }),
    })
  },
  async unloadModel(name: string): Promise<void> {
    await fetch('/api/models/unload', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name }),
    })
  },

  async addToLibrary(entry: Partial<LibraryModel> & { name: string }): Promise<LibraryModel> {
    return json<LibraryModel>(
      await fetch('/api/library/add', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(entry),
      }),
    )
  },

  async forgetModel(name: string): Promise<void> {
    await fetch('/api/library/forget', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name }),
    })
  },

  async searchLibrary(q: string): Promise<{ ok: boolean; results: SearchResult[]; error: string | null }> {
    return json(await fetch(`/api/library/search?q=${encodeURIComponent(q)}`))
  },

  async popularLibrary(): Promise<{ ok: boolean; results: SearchResult[]; error: string | null }> {
    return json(await fetch('/api/library/popular'))
  },

  // --- workflows ---
  async workflows(): Promise<Workflow[]> {
    return (await json<{ workflows: Workflow[] }>(await fetch('/api/workflows'))).workflows
  },
  async getWorkflow(id: number): Promise<Workflow> {
    return json<Workflow>(await fetch(`/api/workflows/${id}`))
  },
  async createWorkflow(body: Partial<Workflow>): Promise<Workflow> {
    return json<Workflow>(await fetch('/api/workflows', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },
  async updateWorkflow(id: number, body: Partial<Workflow>): Promise<Workflow> {
    return json<Workflow>(await fetch(`/api/workflows/${id}`, {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },
  async deleteWorkflow(id: number): Promise<void> {
    await fetch(`/api/workflows/${id}`, { method: 'DELETE' })
  },
  async planWorkflow(goal: string, model_id: string): Promise<{ name: string; steps: WorkflowStep[] }> {
    return json(await fetch('/api/workflows/plan', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ goal, model_id }),
    }))
  },
  async workflowSafety(): Promise<WorkflowSafety> {
    return json<WorkflowSafety>(await fetch('/api/workflows/safety'))
  },
  async runWorkflow(id: number, options?: { allow_host_generated_code?: boolean }): Promise<WorkflowRun> {
    return json<WorkflowRun>(await fetch(`/api/workflows/${id}/run`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(options ?? {}),
    }))
  },
  async workflowRuns(id: number): Promise<WorkflowRun[]> {
    return (await json<{ runs: WorkflowRun[] }>(await fetch(`/api/workflows/${id}/runs`))).runs
  },
  async getRun(runId: number): Promise<WorkflowRun> {
    return json<WorkflowRun>(await fetch(`/api/runs/${runId}`))
  },
  async cancelRun(runId: number): Promise<void> {
    await fetch(`/api/runs/${runId}/cancel`, { method: 'POST' })
  },
  async deleteRun(runId: number): Promise<void> {
    await fetch(`/api/runs/${runId}`, { method: 'DELETE' })
  },

  // --- agent (Phase 4b) ---
  async runAgent(body: {
    goal: string; model_id: string; mode?: string; tools?: string[]; max_steps?: number; workspace?: boolean; team?: boolean; data_files?: string[]
  }): Promise<AgentSession> {
    return json<AgentSession>(await fetch('/api/agent/run', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },
  async approveAgent(id: number, approved: boolean): Promise<void> {
    await fetch(`/api/agent/${id}/approve`, {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ approved }),
    })
  },
  async agentFiles(id: number): Promise<{ path: string; size: number }[]> {
    return (await json<{ files: { path: string; size: number }[] }>(await fetch(`/api/agent/${id}/files`))).files
  },
  async agentSessions(): Promise<AgentSession[]> {
    return (await json<{ sessions: AgentSession[] }>(await fetch('/api/agent/sessions'))).sessions
  },
  async agentSession(id: number): Promise<AgentSession> {
    return json<AgentSession>(await fetch(`/api/agent/${id}`))
  },
  async cancelAgent(id: number): Promise<void> {
    await fetch(`/api/agent/${id}/cancel`, { method: 'POST' })
  },
  async deleteAgent(id: number): Promise<void> {
    await fetch(`/api/agent/${id}`, { method: 'DELETE' })
  },

  // --- voice (text-to-speech) ---
  async ttsStatus(): Promise<TtsStatus> {
    return json<TtsStatus>(await fetch('/api/tts/status'))
  },
  async ttsVoices(): Promise<TtsVoice[]> {
    return (await json<{ voices: TtsVoice[] }>(await fetch('/api/tts/voices'))).voices
  },
  async ttsStart(text: string, voice?: string, seed?: number): Promise<TtsJob> {
    return json<TtsJob>(await fetch('/api/tts', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ text, voice, seed }),
    }))
  },
  async ttsJob(id: string): Promise<TtsJob> {
    return json<TtsJob>(await fetch(`/api/tts/jobs/${id}`))
  },
  async ttsCreateVoice(name: string, instruct: string, seed?: number): Promise<TtsVoice> {
    return json<TtsVoice>(await fetch('/api/tts/voices', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name, instruct, seed }),
    }))
  },
  async ttsCloneVoice(file: File, name: string, refText: string, consent: boolean, seed?: number): Promise<TtsVoice> {
    const form = new FormData()
    form.append('audio', file)
    form.append('name', name)
    form.append('ref_text', refText)
    form.append('consent', String(consent))
    if (seed !== undefined) form.append('seed', String(seed))
    return json<TtsVoice>(await fetch('/api/tts/voices/clone', { method: 'POST', body: form }))
  },
  async ttsDeleteVoice(voiceId: string): Promise<void> {
    await fetch(`/api/tts/voices/${encodeURIComponent(voiceId)}`, { method: 'DELETE' })
  },

  // --- voice model management ---
  async ttsModels(): Promise<VoiceModelsResponse> {
    return json<VoiceModelsResponse>(await fetch('/api/tts/models'))
  },
  async ttsModelDownload(repo: string): Promise<VoiceModelJob> {
    return json<VoiceModelJob>(await fetch('/api/tts/models/download', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ repo }),
    }))
  },
  async ttsModelJob(id: string): Promise<VoiceModelJob> {
    return json<VoiceModelJob>(await fetch(`/api/tts/models/download/${id}`))
  },
  async ttsModelRemove(dirName: string): Promise<void> {
    await fetch(`/api/tts/models/${encodeURIComponent(dirName)}`, { method: 'DELETE' })
  },

  // --- reusable schemas ---
  async schemas(): Promise<SavedSchema[]> {
    return (await json<{ schemas: SavedSchema[] }>(await fetch('/api/schemas'))).schemas
  },
  async createSchema(name: string, schema: Record<string, unknown>): Promise<SavedSchema> {
    return json<SavedSchema>(await fetch('/api/schemas', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name, schema_def: schema }),
    }))
  },
  async deleteSchema(id: number): Promise<void> {
    await fetch(`/api/schemas/${id}`, { method: 'DELETE' })
  },

  /** POST /api/models/pull and invoke onEvent for each progress SSE event.
   * Pass an AbortSignal to pause/cancel (aborting closes the connection, which
   * stops the Ollama pull; the partial download is kept and resumes on re-pull). */
  async streamPull(name: string, onEvent: (ev: PullEvent) => void, signal?: AbortSignal): Promise<void> {
    await streamSSE('/api/models/pull', { name }, onEvent, signal)
  },

  /** GET /api/fs/roots — starting points for the file picker. */
  async fsRoots(): Promise<FsRoot[]> {
    return (await json<{ roots: FsRoot[] }>(await fetch('/api/fs/roots'))).roots
  },

  /** GET /api/fs/list — browse a directory (confined to the configured roots). */
  async fsList(path: string, opts?: { dirsOnly?: boolean; ext?: string[] }): Promise<FsListing> {
    const q = new URLSearchParams({ path })
    if (opts?.dirsOnly) q.set('dirs_only', 'true')
    if (opts?.ext?.length) q.set('ext', opts.ext.join(','))
    return json<FsListing>(await fetch(`/api/fs/list?${q.toString()}`))
  },

  /** POST /api/models/import (register a local .gguf file) and stream progress.
   *  Pass `projector` (an mmproj .gguf) to import a vision model's two files. */
  async streamImport(name: string, path: string, projector: string | null, onEvent: (ev: PullEvent) => void): Promise<void> {
    await streamSSE('/api/models/import', { name, path, projector: projector || undefined }, onEvent)
  },

  /** POST /api/models/download — fetch a .gguf (and optional mmproj) from a URL,
   *  then import it. Streams download + import progress as SSE. */
  async streamDownload(name: string, url: string, projectorUrl: string | null, onEvent: (ev: PullEvent) => void): Promise<void> {
    await streamSSE('/api/models/download', { name, url, projector_url: projectorUrl || undefined }, onEvent)
  },

  /** GET /api/models/hf/search — find Hugging Face repos carrying GGUF files. */
  async hfSearch(q: string): Promise<{ ok: boolean; results: HfRepo[]; error: string | null }> {
    return json(await fetch(`/api/models/hf/search?q=${encodeURIComponent(q)}`))
  },

  /** GET /api/models/hf/files — list a repo's .gguf files (size + download URL). */
  async hfFiles(repo: string): Promise<{ ok: boolean; repo: string; files: HfFile[]; error: string | null }> {
    return json(await fetch(`/api/models/hf/files?repo=${encodeURIComponent(repo)}`))
  },

  async settings(): Promise<Settings> {
    return json<Settings>(await fetch('/api/settings'))
  },

  async updateSettings(ollama_host: string, response_profile?: Settings['response_profile']): Promise<Settings> {
    return json<Settings>(
      await fetch('/api/settings', {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ ollama_host, ...(response_profile ? { response_profile } : {}) }),
      }),
    )
  },

  async updateProviderKey(provider: string, api_key: string): Promise<Settings> {
    return json<Settings>(
      await fetch(`/api/settings/provider-keys/${encodeURIComponent(provider)}`, {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ api_key }),
      }),
    )
  },

  async deleteProviderKey(provider: string): Promise<Settings> {
    return json<Settings>(
      await fetch(`/api/settings/provider-keys/${encodeURIComponent(provider)}`, { method: 'DELETE' }),
    )
  },

  async installProviderProfile(profile: unknown): Promise<Settings> {
    return json<Settings>(
      await fetch('/api/settings/provider-profiles', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ profile }),
      }),
    )
  },

  async deleteProviderProfile(provider: string): Promise<Settings> {
    return json<Settings>(
      await fetch(`/api/settings/provider-profiles/${encodeURIComponent(provider)}`, { method: 'DELETE' }),
    )
  },

  async gatewayConnections(): Promise<GatewayConnection[]> {
    return (await json<{ connections: GatewayConnection[] }>(await fetch('/api/gateway/connections'))).connections
  },

  async gatewayEvents(connection_id?: number): Promise<GatewayEvent[]> {
    const qs = connection_id ? `?connection_id=${encodeURIComponent(String(connection_id))}` : ''
    return (await json<{ events: GatewayEvent[] }>(await fetch(`/api/gateway/events${qs}`))).events
  },

  async createGatewayConnection(body: Partial<GatewayConnection> & {
    name: string
    model_alias: string
    api_style: string
    route_type: string
    route_config: Record<string, unknown>
    limits: Record<string, unknown>
    enabled?: boolean
  }): Promise<{ connection: GatewayConnection; token: string }> {
    return json<{ connection: GatewayConnection; token: string }>(await fetch('/api/gateway/connections', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },

  async updateGatewayConnection(id: number, body: Partial<GatewayConnection>): Promise<GatewayConnection> {
    return json<GatewayConnection>(await fetch(`/api/gateway/connections/${id}`, {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },

  async rotateGatewayConnectionToken(id: number): Promise<{ connection: GatewayConnection; token: string }> {
    return json<{ connection: GatewayConnection; token: string }>(
      await fetch(`/api/gateway/connections/${id}/rotate-token`, { method: 'POST' }),
    )
  },

  async deleteGatewayConnection(id: number): Promise<void> {
    await json<{ ok: boolean }>(await fetch(`/api/gateway/connections/${id}`, { method: 'DELETE' }))
  },

  async testGatewayConnection(id: number, prompt: string): Promise<GatewayTestResult> {
    return json<GatewayTestResult>(await fetch(`/api/gateway/connections/${id}/test`, {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ prompt }),
    }))
  },

  async embedChats(): Promise<EmbedChat[]> {
    return (await json<{ chats: EmbedChat[] }>(await fetch('/api/embed/chats'))).chats
  },

  async createEmbedChat(body: {
    name: string
    connection_id: number
    allowed_origins: string[]
    widget_config: Record<string, unknown>
    limits: Record<string, unknown>
    enabled?: boolean
  }): Promise<{ chat: EmbedChat; key: string }> {
    return json<{ chat: EmbedChat; key: string }>(await fetch('/api/embed/chats', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },

  async updateEmbedChat(id: number, body: Partial<EmbedChat>): Promise<EmbedChat> {
    return json<EmbedChat>(await fetch(`/api/embed/chats/${id}`, {
      method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }))
  },

  async rotateEmbedChatKey(id: number): Promise<{ chat: EmbedChat; key: string }> {
    return json<{ chat: EmbedChat; key: string }>(
      await fetch(`/api/embed/chats/${id}/rotate-key`, { method: 'POST' }),
    )
  },

  async deleteEmbedChat(id: number): Promise<void> {
    await json<{ ok: boolean }>(await fetch(`/api/embed/chats/${id}`, { method: 'DELETE' }))
  },

  async embedChatTranscripts(id: number, limit = 25): Promise<{ transcripts: EmbedTranscript[]; count: number }> {
    return json<{ transcripts: EmbedTranscript[]; count: number }>(await fetch(`/api/embed/chats/${id}/transcripts?limit=${encodeURIComponent(String(limit))}`))
  },

  async deleteEmbedChatTranscripts(id: number): Promise<{ deleted: number }> {
    return json<{ deleted: number }>(await fetch(`/api/embed/chats/${id}/transcripts`, { method: 'DELETE' }))
  },

  async remoteNodes(): Promise<RemoteNode[]> {
    return (await json<{ nodes: RemoteNode[] }>(await fetch('/api/remote-nodes'))).nodes
  },

  async remoteNodeEvents(): Promise<RemoteNodeEvent[]> {
    return (await json<{ events: RemoteNodeEvent[] }>(await fetch('/api/remote-nodes/events'))).events
  },

  async nodeServing(): Promise<NodeServingInfo> {
    return json<NodeServingInfo>(await fetch('/api/settings/node-serving'))
  },

  async rotateNodeServingToken(): Promise<{ info: NodeServingInfo; token: string }> {
    return json<{ info: NodeServingInfo; token: string }>(
      await fetch('/api/settings/node-serving/token', { method: 'POST' }),
    )
  },

  async deleteNodeServingToken(): Promise<NodeServingInfo> {
    return (await json<{ info: NodeServingInfo }>(
      await fetch('/api/settings/node-serving/token', { method: 'DELETE' }),
    )).info
  },

  async createRemoteNode(body: { name: string; base_url: string; token: string; slug?: string; enabled?: boolean; timeout_seconds?: number; max_request_bytes?: number }): Promise<RemoteNode> {
    return (await json<{ node: RemoteNode }>(await fetch('/api/remote-nodes', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    }))).node
  },

  async updateRemoteNode(id: number, body: Partial<{ name: string; base_url: string; token: string; slug: string; enabled: boolean; timeout_seconds: number; max_request_bytes: number }>): Promise<RemoteNode> {
    return (await json<{ node: RemoteNode }>(await fetch(`/api/remote-nodes/${id}`, {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    }))).node
  },

  async deleteRemoteNode(id: number): Promise<void> {
    await json<{ ok: boolean }>(await fetch(`/api/remote-nodes/${id}`, { method: 'DELETE' }))
  },

  async checkRemoteNode(id: number): Promise<{ ok: boolean; node: RemoteNode; check?: { model_count?: number; latency_ms?: number }; error?: string }> {
    return json<{ ok: boolean; node: RemoteNode; check?: { model_count?: number; latency_ms?: number }; error?: string }>(
      await fetch(`/api/remote-nodes/${id}/check`, { method: 'POST' }),
    )
  },

  async uploadChatAttachment(file: File): Promise<ChatAttachment> {
    const data = new FormData()
    data.append('file', file)
    const res = await json<{ attachment: { id: string; name: string; size: number; type: string; kind: 'image' | 'file' } }>(
      await fetch('/api/chat/attachments', { method: 'POST', body: data }),
    )
    return {
      id: res.attachment.id,
      server_id: res.attachment.id,
      name: res.attachment.name,
      size: res.attachment.size,
      type: res.attachment.type,
      kind: res.attachment.kind,
      url: res.attachment.kind === 'image' ? `/api/chat/attachments/${res.attachment.id}/content` : undefined,
      status: 'ready',
    }
  },

  /** POST /api/chat and invoke onEvent for each streamed SSE event. */
  async streamChat(
    body: {
      conversation_id: number
      model_id: string
      content: string
      pattern_id?: string
      members?: string[]
      judge?: string
      member_roles?: Record<string, string>
      participants?: string[]
      attachments?: string[]
      use_web?: boolean
      use_docs?: boolean
      use_memory?: boolean
      doc_tags?: string[]
      memory_tags?: string[]
      fetch_urls?: string[]
      memory_mode?: 'auto' | 'last_n' | 'off'
      memory_turns?: number
      compact_now?: boolean
      compact_model?: string
      allow_paid_compaction?: boolean
      tool_calling?: boolean
      tool_mode?: 'read_only'
      tool_calling_max_steps?: number
      mcp_tools?: string[]
      regenerate?: boolean
      edit_last?: boolean
    },
    onEvent: (ev: StreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    })
    if (!res.ok || !res.body) throw new Error(`chat failed: ${res.status}`)

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let idx: number
      while ((idx = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, idx)
        buffer = buffer.slice(idx + 2)
        if (frame.startsWith('data: ')) {
          onEvent(JSON.parse(frame.slice(6)) as StreamEvent)
        }
      }
    }
  },

  /** POST /api/complete and invoke onEvent for each streamed SSE event. */
  async streamComplete(
    body: {
      messages: { role: 'system' | 'user' | 'assistant'; content: string }[]
      model_id: string
      pattern_id?: string
      members?: string[]
      judge?: string
      participants?: string[]
      use_web?: boolean
      use_docs?: boolean
      use_memory?: boolean
      doc_tags?: string[]
      memory_tags?: string[]
      fetch_urls?: string[]
      compact_now?: boolean
      compact_model?: string
      allow_paid_compaction?: boolean
    },
    onEvent: (ev: StreamEvent) => void,
  ): Promise<void> {
    const res = await fetch('/api/complete', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    })
    if (!res.ok || !res.body) throw new Error(`complete failed: ${res.status}`)

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let idx: number
      while ((idx = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, idx)
        buffer = buffer.slice(idx + 2)
        if (frame.startsWith('data: ')) {
          onEvent(JSON.parse(frame.slice(6)) as StreamEvent)
        }
      }
    }
  },
}
