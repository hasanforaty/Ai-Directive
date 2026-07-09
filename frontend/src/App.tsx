import { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import { useDownloads } from './downloadStore'
import type { AgentRole, ChatAttachment, Conversation, CouncilState, Message, Model, StreamEvent, ToolSpec } from './types'
import { NavRail } from './components/NavRail'
import type { View } from './components/NavRail'
import { ConversationList } from './components/ConversationList'
import { ChatView } from './components/ChatView'
import { ParticipantPicker } from './components/ParticipantPicker'
import { BookOpen, Brain, ChevronLeft, ChevronRight, Cpu, Database, Globe, Lightbulb, Link2, Plus, SlidersHorizontal, Sparkles, Users, Wrench, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Checkbox } from '@/components/ui/checkbox'
import { FirstRunBanner } from './components/FirstRunBanner'
import { ModelSelector } from './components/ModelSelector'

// Non-chat pages load on first visit (code-split chunks), keeping the initial
// bundle to the chat workspace. Named exports need the {default} shim.
const SettingsPage = lazy(() => import('./components/SettingsPage').then((m) => ({ default: m.SettingsPage })))
const ModelsPage = lazy(() => import('./components/ModelsPage').then((m) => ({ default: m.ModelsPage })))
const WorkflowsPage = lazy(() => import('./components/WorkflowsPage').then((m) => ({ default: m.WorkflowsPage })))
const AgentPage = lazy(() => import('./components/AgentPage').then((m) => ({ default: m.AgentPage })))
const RagPage = lazy(() => import('./components/RagPage').then((m) => ({ default: m.RagPage })))
const ComparePage = lazy(() => import('./components/ComparePage').then((m) => ({ default: m.ComparePage })))
const ResearchPage = lazy(() => import('./components/ResearchPage').then((m) => ({ default: m.ResearchPage })))
const DevPage = lazy(() => import('./components/DevPage').then((m) => ({ default: m.DevPage })))
const MemoryPage = lazy(() => import('./components/MemoryPage').then((m) => ({ default: m.MemoryPage })))
const VoicesPage = lazy(() => import('./components/VoicesPage').then((m) => ({ default: m.VoicesPage })))
import { toast } from 'sonner'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import './App.css'

const LAST_MODEL_KEY = 'ai-directive:last-model'
const CHAT_MEMORY_MODE_KEY = 'ai-directive:chat-memory-mode'
const CHAT_MEMORY_TURNS_KEY = 'ai-directive:chat-memory-turns'
type ChatMemoryMode = 'auto' | 'last_n' | 'off'
type ChatMode = 'single_chat' | 'solo_performance' | 'self_refine'
type PanelMode = 'council' | 'debate'
type QueuedChatMessage = { id: number; content: string; attachments: ChatAttachment[] }
type ConversationKind = 'chat' | 'council' | 'group'

function conversationKindForView(view: View): ConversationKind | null {
  if (view === 'chat') return 'chat'
  if (view === 'council') return 'council'
  if (view === 'group') return 'group'
  return null
}

function normalizeUrls(value: string): string[] {
  const seen = new Set<string>()
  return value.split(/[\n,]/).map((url) => url.trim()).filter((url) => {
    if (!url || seen.has(url)) return false
    seen.add(url)
    return true
  })
}

function CouncilPersonasPopover({ members, roles, memberRoles, setMemberRoles }: {
  members: string[]
  roles: AgentRole[]
  memberRoles: Record<string, string>
  setMemberRoles: (next: Record<string, string>) => void
}) {
  const activeCount = members.filter((m) => memberRoles[m]).length
  if (!members.length || !roles.length) return null
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button size="lg" variant={activeCount ? 'default' : 'outline'} className="gap-1.5" title="Give each council seat a persona (viewpoint diversity)">
          <Users className="size-3.5" />
          Personas
          {activeCount > 0 && (
            <span className="rounded-full bg-background/20 px-1.5 py-0 text-[10px] leading-4">{activeCount}</span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 space-y-2 p-3">
        <div className="text-sm font-medium">Member personas</div>
        <p className="text-xs text-muted-foreground">
          Each seat answers with its persona's system prompt — diverse viewpoints
          for the judge to weigh, not an accuracy guarantee.
        </p>
        {members.map((m) => (
          <label key={m} className="block text-xs text-muted-foreground">
            <span className="block truncate" title={m}>{m}</span>
            <select
              className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              value={memberRoles[m] ?? ''}
              onChange={(e) => {
                const next = { ...memberRoles }
                if (e.target.value) next[m] = e.target.value
                else delete next[m]
                setMemberRoles(next)
              }}
            >
              <option value="">No persona</option>
              {roles.map((r) => <option key={r.name} value={r.name} title={r.description}>{r.name}</option>)}
            </select>
          </label>
        ))}
      </PopoverContent>
    </Popover>
  )
}


function PersonaPopover({ conversation, onSaved }: {
  conversation: Conversation | null
  onSaved: (conv: Conversation) => void
}) {
  const [open, setOpen] = useState(false)
  const [prompt, setPrompt] = useState('')
  const [temp, setTemp] = useState('')
  const [saving, setSaving] = useState(false)
  const persisted = Boolean(conversation && conversation.id > 0)
  const active = Boolean(conversation?.system_prompt || conversation?.temperature != null)

  useEffect(() => {
    if (!open) return
    setPrompt(conversation?.system_prompt ?? '')
    setTemp(conversation?.temperature != null ? String(conversation.temperature) : '')
  }, [open, conversation?.id])

  async function save() {
    if (!conversation || conversation.id < 0) return
    const parsed = temp.trim() === '' ? null : Number(temp)
    if (parsed !== null && (!Number.isFinite(parsed) || parsed < 0 || parsed > 2)) {
      toast.error('Temperature must be between 0 and 2')
      return
    }
    setSaving(true)
    try {
      const updated = await api.updateConversation(conversation.id, {
        system_prompt: prompt.trim() || null,
        temperature: parsed,
      })
      onSaved({ ...conversation, system_prompt: updated.system_prompt, temperature: updated.temperature })
      toast.success('Conversation behavior saved')
      setOpen(false)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          size="lg"
          variant={active ? 'default' : 'outline'}
          className="gap-1.5"
          disabled={!persisted}
          title={persisted ? 'Per-conversation system prompt and temperature' : 'Send a message first'}
        >
          <Sparkles className="size-3.5" />
          Persona
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 space-y-2 p-3">
        <div className="text-sm font-medium">Conversation behavior</div>
        <label className="block text-xs text-muted-foreground">
          System prompt (applies to every turn in this conversation)
          <textarea
            className="mt-1 min-h-24 w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
            placeholder="e.g. You are a strict code reviewer. Be terse."
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
          />
        </label>
        <label className="block text-xs text-muted-foreground">
          Temperature (0–2, blank = model default)
          <Input className="mt-1" inputMode="decimal" placeholder="e.g. 0.2"
                 value={temp} onChange={(e) => setTemp(e.target.value)} />
        </label>
        <Button onClick={() => void save()} disabled={saving} className="w-full">
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </PopoverContent>
    </Popover>
  )
}


function ChatToolsPopover({
  useDocs,
  setUseDocs,
  ragTags,
  selectedDocTags,
  setSelectedDocTags,
  useWeb,
  setUseWeb,
  useSecondMind,
  setUseSecondMind,
  fetchUrls,
  setFetchUrls,
  memoryMode,
  setMemoryMode,
  memoryTurns,
  setMemoryTurns,
  compactNext,
  setCompactNext,
  compactModel,
  setCompactModel,
  toolCalling,
  setToolCalling,
  toolCallingMaxSteps,
  setToolCallingMaxSteps,
  toolCallingAvailable,
  mcpTools,
  mcpToolSelection,
  setMcpToolSelection,
  models,
}: {
  useDocs: boolean
  setUseDocs: (value: boolean) => void
  ragTags: string[]
  selectedDocTags: string[]
  setSelectedDocTags: (value: string[]) => void
  useWeb: boolean
  setUseWeb: (value: boolean) => void
  useSecondMind: boolean
  setUseSecondMind: (value: boolean) => void
  fetchUrls: string[]
  setFetchUrls: (value: string[]) => void
  memoryMode: ChatMemoryMode
  setMemoryMode: (value: ChatMemoryMode) => void
  memoryTurns: number
  setMemoryTurns: (value: number) => void
  compactNext: boolean
  setCompactNext: (value: boolean) => void
  compactModel: string
  setCompactModel: (value: string) => void
  toolCalling: boolean
  setToolCalling: (value: boolean) => void
  toolCallingMaxSteps: number
  setToolCallingMaxSteps: (value: number) => void
  toolCallingAvailable: boolean
  mcpTools: ToolSpec[]
  mcpToolSelection: string[] | null
  setMcpToolSelection: (value: string[] | null) => void
  models: Model[]
}) {
  const [panel, setPanel] = useState<'main' | 'documents' | 'web-fetch' | 'memory' | 'compacting' | 'agentic-tools'>('main')
  const [urlInput, setUrlInput] = useState('')
  const activeCount = Number(useDocs) + Number(useWeb) + Number(fetchUrls.length > 0) + Number(useSecondMind) + Number(memoryMode !== 'auto') + Number(compactNext) + Number(toolCalling && toolCallingAvailable)
  const docScope = selectedDocTags.length ? selectedDocTags.join(', ') : 'All Knowledge'
  const memorySummary = memoryMode === 'auto' ? 'Rolling summary' : memoryMode === 'last_n' ? `${memoryTurns} recent messages` : 'Current turn only'
  const compactModelLabel = compactModel ? (models.find((model) => model.id === compactModel)?.label ?? compactModel) : 'Auto model'
  const toggleTag = (tag: string) => {
    setSelectedDocTags(selectedDocTags.includes(tag)
      ? selectedDocTags.filter((item) => item !== tag)
      : [...selectedDocTags, tag])
  }
  const mcpToolNames = mcpTools.map((t) => t.name)
  const isMcpToolChecked = (name: string) => mcpToolSelection === null || mcpToolSelection.includes(name)
  const toggleMcpTool = (name: string) => {
    const current = mcpToolSelection ?? mcpToolNames
    const next = current.includes(name) ? current.filter((n) => n !== name) : [...current, name]
    // All checked again -> collapse back to "all" (undefined on the wire).
    setMcpToolSelection(mcpToolNames.every((n) => next.includes(n)) ? null : next)
  }
  const addFetchUrls = () => {
    const urls = normalizeUrls(urlInput)
    if (!urls.length) return
    setFetchUrls([...fetchUrls, ...urls.filter((url) => !fetchUrls.includes(url))])
    setUrlInput('')
  }
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button size="lg" variant={activeCount ? 'default' : 'outline'} className="gap-1.5">
          <SlidersHorizontal className="size-3.5" />
          Tools
          {activeCount > 0 && (
            <span className="rounded-full bg-background/20 px-1.5 py-0 text-[10px] leading-4">
              {activeCount}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-2">
        {panel === 'documents' ? (
          <div className="space-y-2">
            <button
              type="button"
              onClick={() => setPanel('main')}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm font-medium hover:bg-accent"
            >
              <ChevronLeft className="size-4" />
              Back
            </button>
            <div className="rounded-md px-2 py-2">
              <div className="mb-1 flex items-center gap-2">
                <BookOpen className="size-4 text-primary" />
                <div className="text-sm font-medium">Knowledge settings</div>
              </div>
              <div className="text-xs text-muted-foreground">
                Limit document grounding to selected tags.
              </div>
            </div>
            <button
              type="button"
              onClick={() => setSelectedDocTags([])}
              className={`flex w-full items-center justify-between rounded-md px-2 py-2 text-left text-sm hover:bg-accent ${selectedDocTags.length === 0 ? 'bg-accent text-accent-foreground' : ''}`}
            >
              <span>All Knowledge</span>
              <span className="text-xs text-muted-foreground">{ragTags.length} tag{ragTags.length === 1 ? '' : 's'}</span>
            </button>
            {ragTags.length === 0 ? (
              <div className="rounded-md border border-dashed border-border px-2 py-3 text-sm text-muted-foreground">
                No tags yet. Add tags from the Knowledge page.
              </div>
            ) : (
              <div className="max-h-56 space-y-1 overflow-y-auto pr-1">
                {ragTags.map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    onClick={() => toggleTag(tag)}
                    className={`flex w-full items-center justify-between rounded-md px-2 py-2 text-left text-sm hover:bg-accent ${selectedDocTags.includes(tag) ? 'bg-primary text-primary-foreground' : ''}`}
                  >
                    <span className="truncate">{tag}</span>
                    {selectedDocTags.includes(tag) && <span className="text-xs">selected</span>}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : panel === 'web-fetch' ? (
          <div className="space-y-2">
            <button
              type="button"
              onClick={() => setPanel('main')}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm font-medium hover:bg-accent"
            >
              <ChevronLeft className="size-4" />
              Back
            </button>
            <div className="rounded-md px-2 py-2">
              <div className="mb-1 flex items-center gap-2">
                <Link2 className="size-4 text-primary" />
                <div className="text-sm font-medium">Web fetch settings</div>
              </div>
              <div className="text-xs text-muted-foreground">Fetch exact public URLs into this turn.</div>
            </div>
            <div className="flex gap-2 px-2">
              <Input
                value={urlInput}
                onChange={(event) => setUrlInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault()
                    addFetchUrls()
                  }
                }}
                placeholder="https://example.com/page"
                className="h-8"
              />
              <Button type="button" size="sm" onClick={addFetchUrls} aria-label="Add URL">
                <Plus className="size-4" />
              </Button>
            </div>
            {fetchUrls.length === 0 ? (
              <div className="rounded-md border border-dashed border-border px-2 py-3 text-sm text-muted-foreground">
                No URLs added.
              </div>
            ) : (
              <div className="max-h-52 space-y-1 overflow-y-auto pr-1">
                {fetchUrls.map((url) => (
                  <div key={url} className="flex items-center gap-2 rounded-md border border-border px-2 py-1.5 text-sm">
                    <span className="min-w-0 flex-1 truncate">{url}</span>
                    <button
                      type="button"
                      className="rounded-sm text-muted-foreground hover:text-foreground"
                      onClick={() => setFetchUrls(fetchUrls.filter((item) => item !== url))}
                      aria-label={`Remove ${url}`}
                    >
                      <X className="size-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : panel === 'memory' ? (
          <div className="space-y-2">
            <button
              type="button"
              onClick={() => setPanel('main')}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm font-medium hover:bg-accent"
            >
              <ChevronLeft className="size-4" />
              Back
            </button>
            <div className="rounded-md px-2 py-2">
              <div className="mb-1 flex items-center gap-2">
                <Brain className="size-4 text-primary" />
                <div className="text-sm font-medium">Chat memory settings</div>
              </div>
              <div className="text-xs text-muted-foreground">Control how much conversation history is sent with each request.</div>
            </div>
            <div className="space-y-2 px-2">
              <label className="text-xs font-medium text-muted-foreground">Mode</label>
              <Select value={memoryMode} onValueChange={(value) => setMemoryMode(value as ChatMemoryMode)}>
                <SelectTrigger size="sm" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">Auto</SelectItem>
                  <SelectItem value="last_n">Last messages</SelectItem>
                  <SelectItem value="off">Off</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2 px-2">
              <label className="text-xs font-medium text-muted-foreground">Messages</label>
              <Input
                type="number"
                min={1}
                max={200}
                value={memoryTurns}
                disabled={memoryMode !== 'last_n'}
                onChange={(e) => setMemoryTurns(Number(e.target.value))}
                aria-label="Memory message count"
                className="h-8"
              />
            </div>
          </div>
        ) : panel === 'compacting' ? (
          <div className="space-y-2">
            <button
              type="button"
              onClick={() => setPanel('main')}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm font-medium hover:bg-accent"
            >
              <ChevronLeft className="size-4" />
              Back
            </button>
            <div className="rounded-md px-2 py-2">
              <div className="mb-1 flex items-center gap-2">
                <SlidersHorizontal className="size-4 text-primary" />
                <div className="text-sm font-medium">Context compacting</div>
              </div>
              <div className="text-xs text-muted-foreground">Summarize older turns before a larger job or when the prompt budget is tight.</div>
            </div>
            <label className="flex cursor-pointer items-center justify-between gap-3 rounded-md px-2 py-2 hover:bg-accent">
              <span className="min-w-0">
                <span className="block text-sm font-medium">Compact next turn</span>
                <span className="block truncate text-xs text-muted-foreground">
                  {compactNext ? 'Will compact before the next request' : 'Run manually before the next request'}
                </span>
              </span>
              <Switch checked={compactNext} onCheckedChange={setCompactNext} />
            </label>
            <div className="space-y-2 px-2">
              <div className="flex items-center justify-between gap-2">
                <label className="text-xs font-medium text-muted-foreground">Compacting model</label>
                {compactModel && (
                  <button
                    type="button"
                    onClick={() => setCompactModel('')}
                    className="text-xs text-primary hover:underline"
                  >
                    Use auto
                  </button>
                )}
              </div>
              <ModelSelector
                value={compactModel}
                onChange={setCompactModel}
                models={models}
                placeholder="Auto compaction model"
                className="w-full"
              />
            </div>
          </div>
        ) : panel === 'agentic-tools' ? (
          <div className="space-y-2">
            <button
              type="button"
              onClick={() => setPanel('main')}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-sm font-medium hover:bg-accent"
            >
              <ChevronLeft className="size-4" />
              Back
            </button>
            <div className="rounded-md px-2 py-2">
              <div className="mb-1 flex items-center gap-2">
                <Wrench className="size-4 text-primary" />
                <div className="text-sm font-medium">Agentic tools</div>
              </div>
              <div className="text-xs text-muted-foreground">
                Supported today: a bounded read-only tool loop for Single Chat.
              </div>
            </div>
            <label className={`flex items-center justify-between gap-3 rounded-md px-2 py-2 ${toolCallingAvailable ? 'cursor-pointer hover:bg-accent' : 'opacity-60'}`}>
              <span className="min-w-0">
                <span className="block text-sm font-medium">Read-only tool loop</span>
                <span className="block truncate text-xs text-muted-foreground">
                  {toolCallingAvailable ? 'May use enabled Web, Knowledge, Memory, and read-only MCP tools' : 'Available only in Single Chat'}
                </span>
              </span>
              <Switch checked={toolCalling && toolCallingAvailable} disabled={!toolCallingAvailable} onCheckedChange={setToolCalling} />
            </label>
            <div className="space-y-2 px-2">
              <label className="text-xs font-medium text-muted-foreground">Max tool steps</label>
              <Input
                type="number"
                min={1}
                max={8}
                value={toolCallingMaxSteps}
                disabled={!toolCallingAvailable}
                onChange={(event) => setToolCallingMaxSteps(Number(event.target.value))}
                aria-label="Maximum read-only tool steps"
                className="h-8"
              />
            </div>
            {mcpTools.length > 0 && (
              <div className="space-y-1 px-2">
                <label className="text-xs font-medium text-muted-foreground">MCP tools</label>
                <div className="max-h-40 space-y-1 overflow-y-auto pr-1">
                  {mcpTools.map((tool) => (
                    <label
                      key={tool.name}
                      className={`flex items-center gap-2 rounded-md px-1.5 py-1.5 text-sm ${toolCallingAvailable ? 'cursor-pointer hover:bg-accent' : ''}`}
                    >
                      <Checkbox
                        checked={isMcpToolChecked(tool.name)}
                        disabled={!toolCallingAvailable}
                        onCheckedChange={() => toggleMcpTool(tool.name)}
                      />
                      <span className="min-w-0 truncate">
                        {tool.server ? `${tool.server} → ${tool.name}` : tool.name}
                      </span>
                    </label>
                  ))}
                </div>
              </div>
            )}
            <div className="rounded-md border border-dashed border-border p-2">
              {[
                { label: 'Fusion', detail: 'Multi-model consensus inside Chat', icon: Sparkles },
                { label: 'Advisor', detail: 'Consult a stronger model for guidance', icon: Lightbulb },
                { label: 'Subagent', detail: 'Delegate a bounded read-only subtask', icon: Cpu },
              ].map((item) => {
                const Icon = item.icon
                return (
                  <div key={item.label} className="flex items-center justify-between gap-3 rounded-md px-1.5 py-2 opacity-55">
                    <span className="flex min-w-0 items-center gap-2">
                      <Icon className="size-4 shrink-0 text-muted-foreground" />
                      <span className="min-w-0">
                        <span className="block text-sm font-medium">{item.label}</span>
                        <span className="block truncate text-xs text-muted-foreground">{item.detail}</span>
                      </span>
                    </span>
                    <span className="shrink-0 rounded-md border border-border bg-secondary px-2 py-0.5 text-[11px] text-muted-foreground">planned</span>
                  </div>
                )
              })}
            </div>
          </div>
        ) : (
          <div className="space-y-1">
            <div className="flex items-center justify-between gap-2 rounded-md px-2 py-2 hover:bg-accent">
              <button
                type="button"
                onClick={() => setPanel('documents')}
                className="flex min-w-0 flex-1 items-center gap-2 text-left"
              >
                <BookOpen className="size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">Documents</span>
                  <span className="block truncate text-xs text-muted-foreground">{docScope}</span>
                </span>
              </button>
              <Switch checked={useDocs} onCheckedChange={setUseDocs} />
              <button
                type="button"
                onClick={() => setPanel('documents')}
                className="rounded-sm p-1 text-muted-foreground hover:text-foreground"
                aria-label="Document grounding settings"
              >
                <ChevronRight className="size-4" />
              </button>
            </div>
            <label className="flex cursor-pointer items-center justify-between gap-3 rounded-md px-2 py-2 hover:bg-accent">
              <span className="flex min-w-0 items-center gap-2">
                <Globe className="size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">Web search</span>
                  <span className="block truncate text-xs text-muted-foreground">Use the configured search service</span>
                </span>
              </span>
              <Switch checked={useWeb} onCheckedChange={setUseWeb} />
            </label>
            <button
              type="button"
              onClick={() => setPanel('web-fetch')}
              className="flex w-full items-center justify-between gap-3 rounded-md px-2 py-2 text-left hover:bg-accent"
            >
              <span className="flex min-w-0 items-center gap-2">
                <Link2 className="size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">Web fetch</span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {fetchUrls.length ? `${fetchUrls.length} URL${fetchUrls.length === 1 ? '' : 's'}` : 'Retrieve exact URLs'}
                  </span>
                </span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
            </button>
            <label className="flex cursor-pointer items-center justify-between gap-3 rounded-md px-2 py-2 hover:bg-accent">
              <span className="flex min-w-0 items-center gap-2">
                <Database className="size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">Second Mind</span>
                  <span className="block truncate text-xs text-muted-foreground">Recall long-lived Memory notes</span>
                </span>
              </span>
              <Switch checked={useSecondMind} onCheckedChange={setUseSecondMind} />
            </label>
            <button
              type="button"
              onClick={() => setPanel('memory')}
              className="flex w-full items-center justify-between gap-3 rounded-md px-2 py-2 text-left hover:bg-accent"
            >
              <span className="flex min-w-0 items-center gap-2">
                <Brain className="size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">Chat memory</span>
                  <span className="block truncate text-xs text-muted-foreground">{memorySummary}</span>
                </span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
            </button>
            <button
              type="button"
              onClick={() => setPanel('compacting')}
              className="flex w-full items-center justify-between gap-3 rounded-md px-2 py-2 text-left hover:bg-accent"
            >
              <span className="flex min-w-0 items-center gap-2">
                <SlidersHorizontal className="size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">Context compacting</span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {compactNext ? `Next turn · ${compactModelLabel}` : compactModelLabel}
                  </span>
                </span>
              </span>
              <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
            </button>
            <div className={`flex items-center justify-between gap-2 rounded-md px-2 py-2 ${toolCallingAvailable ? 'hover:bg-accent' : 'opacity-60'}`}>
              <button
                type="button"
                onClick={() => setPanel('agentic-tools')}
                className="flex min-w-0 flex-1 items-center gap-2 text-left"
              >
                <Wrench className="size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block text-sm font-medium">Agentic tools</span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {toolCallingAvailable ? `Read-only loop · ${toolCallingMaxSteps} step${toolCallingMaxSteps === 1 ? '' : 's'}` : 'Single chat only'}
                  </span>
                </span>
              </button>
              <Switch
                checked={toolCalling && toolCallingAvailable}
                disabled={!toolCallingAvailable}
                onCheckedChange={setToolCalling}
              />
              <button
                type="button"
                onClick={() => setPanel('agentic-tools')}
                className="rounded-sm p-1 text-muted-foreground hover:text-foreground"
                aria-label="Agentic tool settings"
              >
                <ChevronRight className="size-4" />
              </button>
            </div>
          </div>
        )}
      </PopoverContent>
    </Popover>
  )
}

export default function App() {
  const [models, setModels] = useState<Model[]>([])
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [active, setActive] = useState<Conversation | null>(null)
  const [modelId, setModelId] = useState<string>(() => localStorage.getItem(LAST_MODEL_KEY) ?? '')
  const [members, setMembers] = useState<string[]>([])
  const [memberRoles, setMemberRoles] = useState<Record<string, string>>({})
  const [personaRoles, setPersonaRoles] = useState<AgentRole[]>([])
  const [judge, setJudge] = useState<string>('')
  const [participants, setParticipants] = useState<string[]>([])
  const [streaming, setStreaming] = useState(false)
  const [showParticipants, setShowParticipants] = useState(false)
  const [useWeb, setUseWeb] = useState(false)
  const [useDocs, setUseDocs] = useState(false)
  const [useSecondMind, setUseSecondMind] = useState(false)
  const [fetchUrls, setFetchUrls] = useState<string[]>([])
  const [ragTags, setRagTags] = useState<string[]>([])
  const [selectedDocTags, setSelectedDocTags] = useState<string[]>([])
  const [memoryMode, setMemoryModeState] = useState<ChatMemoryMode>(() => {
    const saved = localStorage.getItem(CHAT_MEMORY_MODE_KEY)
    return saved === 'last_n' || saved === 'off' ? saved : 'auto'
  })
  const [memoryTurns, setMemoryTurnsState] = useState(() => {
    const saved = Number(localStorage.getItem(CHAT_MEMORY_TURNS_KEY))
    return Number.isFinite(saved) && saved >= 1 ? Math.min(200, Math.max(1, Math.round(saved))) : 24
  })
  const [compactNext, setCompactNext] = useState(false)
  const [compactModel, setCompactModel] = useState('')
  const [toolCalling, setToolCalling] = useState(false)
  const [toolCallingMaxSteps, setToolCallingMaxStepsState] = useState(4)
  const [mcpTools, setMcpTools] = useState<ToolSpec[]>([])
  // null = all available read-only MCP tools enabled (default, sent as
  // `mcp_tools: undefined` so newly-added servers stay on). A list is the
  // explicit checked subset, which may be empty.
  const [mcpToolSelection, setMcpToolSelection] = useState<string[] | null>(null)
  const [chatMode, setChatMode] = useState<ChatMode>('single_chat')
  const [panelMode, setPanelMode] = useState<PanelMode>('council')
  const [queuedMessages, setQueuedMessages] = useState<QueuedChatMessage[]>([])
  const [view, setView] = useState<View>('chat')
  const activeRef = useRef<Conversation | null>(null)
  const viewRef = useRef<View>('chat')
  const queuedRef = useRef<QueuedChatMessage[]>([])
  const queuedIdRef = useRef(1)
  const streamRunRef = useRef(0)
  const streamAbortRef = useRef<AbortController | null>(null)
  const dl = useDownloads()

  // The active page decides which interaction pattern a turn uses.
  const pattern = view === 'council' ? panelMode : view === 'group' ? 'group_chat' : chatMode
  const panelPattern = pattern === 'council' || pattern === 'debate'
  const toolCallingAvailable = view === 'chat' && pattern === 'single_chat'
  // Chat-capable only: embedding models (chat === false) can't do completions.
  const chatModels = useMemo(() => models.filter((m) => m.chat), [models])
  const availableModels = useMemo(() => chatModels.filter((m) => m.available), [chatModels])
  useEffect(() => {
    void refreshModels()
    void refreshConversations()
    void refreshRagTags()
    api.tools()
      .then((specs) => {
        const readOnlyMcp = specs.filter((t) => t.source === 'mcp' && !t.mutates)
        setMcpTools(readOnlyMcp)
        setMcpToolSelection((current) => current === null
          ? null
          : current.filter((name) => readOnlyMcp.some((t) => t.name === name)))
      })
      .catch(() => setMcpTools([]))
  }, [])
  useEffect(() => { activeRef.current = active }, [active])
  useEffect(() => { viewRef.current = view }, [view])

  // A finished download (from any page) may add a usable model — refresh pickers.
  useEffect(() => { if (dl.completedCount) void refreshModels() }, [dl.completedCount])

  // Defaults once models load: single-chat model, council panel + judge.
  useEffect(() => {
    if (!availableModels.length) return
    if (!modelId) setModelId(availableModels[0].id)
    if (!members.length) setMembers(availableModels.slice(0, 2).map((m) => m.id))
    if (!judge) setJudge(availableModels[0].id)
    if (!participants.length) setParticipants(availableModels.slice(0, 2).map((m) => m.id))
  }, [availableModels]) // eslint-disable-line react-hooks/exhaustive-deps

  // Each page keeps its own conversation history.
  const convKind = conversationKindForView(view) ?? 'chat'

  async function refreshModels() { setModels(await api.models()) }
  async function refreshConversations(kind: string = convKind) {
    setConversations(await api.conversations(kind))
  }
  async function refreshRagTags() {
    try {
      const next = (await api.ragTags()).map((tag) => tag.name)
      setRagTags(next)
      setSelectedDocTags((current) => current.filter((tag) => next.includes(tag)))
    } catch {
      setRagTags([])
      setSelectedDocTags([])
    }
  }

  // Switch pages: show that page's own conversations, and don't carry an open
  // chat into council (or vice-versa).
  function navigate(v: View) {
    viewRef.current = v
    streamRunRef.current += 1
    setStreaming(false)
    setQueue([])
    setView(v)
    setActive(null)
    activeRef.current = null
    const nextKind = conversationKindForView(v)
    if (nextKind) void refreshConversations(nextKind)
  }

  async function openConversation(id: number) {
    const conv = await api.conversation(id)
    setActive(conv)
    activeRef.current = conv
    if (conv.model_id) setModelId(conv.model_id)
  }

  function newChat() {
    const conv = { id: -1, title: 'New conversation', model_id: modelId || null, created_at: 0, messages: [] }
    setActive(conv)
    activeRef.current = conv
  }

  async function deleteChat(id: number) {
    if (!confirm('Delete this conversation?')) return
    await api.deleteConversation(id)
    if (active?.id === id) setActive(null)
    await refreshConversations()
  }

  function pickModel(id: string) {
    setModelId(id)
    localStorage.setItem(LAST_MODEL_KEY, id)
  }

  function setMemoryMode(value: ChatMemoryMode) {
    setMemoryModeState(value)
    localStorage.setItem(CHAT_MEMORY_MODE_KEY, value)
  }

  function setMemoryTurns(value: number) {
    const next = Math.min(200, Math.max(1, Math.round(Number.isFinite(value) ? value : 24)))
    setMemoryTurnsState(next)
    localStorage.setItem(CHAT_MEMORY_TURNS_KEY, String(next))
  }

  function setToolCallingMaxSteps(value: number) {
    const next = Math.min(8, Math.max(1, Math.round(Number.isFinite(value) ? value : 4)))
    setToolCallingMaxStepsState(next)
  }

  function setQueue(next: QueuedChatMessage[]) {
    queuedRef.current = next
    setQueuedMessages(next)
  }

  function updateQueuedMessage(id: number, content: string) {
    setQueue(queuedRef.current.map((message) => (
      message.id === id ? { ...message, content } : message
    )))
  }

  function cancelQueuedMessage(id: number) {
    setQueue(queuedRef.current.filter((message) => message.id !== id))
  }

  function stopStreaming() {
    streamAbortRef.current?.abort()
  }

  function regenerateLast() {
    const msgs = activeRef.current?.messages ?? []
    const lastUser = [...msgs].reverse().find((m) => m.role === 'user')
    if (!lastUser) return
    void send(lastUser.content, [], { regenerate: true })
  }

  function editLastUserMessage(text: string) {
    void send(text, [], { editLast: true })
  }

  // Streaming delivers 30-50 tokens/sec; re-rendering the whole transcript per
  // token wastes most of that work. Coalesce token paints to ~20fps and flush
  // exactly on structural events so the final state is never stale.
  function throttledPaint(render: () => void, intervalMs = 50) {
    let timer: number | null = null
    const flush = () => {
      if (timer !== null) { window.clearTimeout(timer); timer = null }
      render()
    }
    const schedule = () => {
      if (timer === null) timer = window.setTimeout(flush, intervalMs)
    }
    return { schedule, flush }
  }

  useEffect(() => {
    if (view !== 'council' || personaRoles.length) return
    void api.agentRoles().then((r) => setPersonaRoles(r.roles)).catch(() => {})
  }, [view])

  function toggleMember(id: string) {
    setMembers((prev) => (prev.includes(id) ? prev.filter((m) => m !== id) : [...prev, id]))
  }
  function toggleParticipant(id: string) {
    setParticipants((prev) => (prev.includes(id) ? prev.filter((m) => m !== id) : [...prev, id]))
  }

  const canSend =
    !panelPattern && pattern !== 'group_chat' ? Boolean(modelId)
      : pattern === 'group_chat' ? participants.length >= 1
      : members.length >= 1 && Boolean(judge)

  const primaryModel = panelPattern ? judge
    : pattern === 'group_chat' ? (participants[0] ?? modelId) : modelId

  async function send(text: string, attachments: ChatAttachment[] = [], opts: { regenerate?: boolean; editLast?: boolean } = {}) {
    if (!canSend) return
    const rewind = Boolean(opts.regenerate || opts.editLast)
    if (rewind && (streaming || pattern === 'group_chat')) return
    if (streaming) {
      setQueue([...queuedRef.current, { id: queuedIdRef.current++, content: text, attachments }])
      return
    }

    let conv = activeRef.current
    if (rewind && (!conv || conv.id < 0)) return
    if (!conv || conv.id < 0) {
      conv = await api.createConversation(primaryModel, convKind)
      conv.messages = []
      activeRef.current = conv
    }
    let history = conv.messages ?? []
    let userMsg: Message = { role: 'user', content: text, attachments: attachments.length ? attachments : undefined }
    if (rewind) {
      // Rewind to the last user turn: regenerate keeps it as-is, editLast
      // replaces it with the new text (v1 edits text only — attachments on
      // the edited turn are dropped). Either way the old answer is replaced
      // (the backend deletes and rewrites it in place).
      const lastUserIdx = history.map((m) => m.role).lastIndexOf('user')
      if (lastUserIdx < 0) return
      userMsg = opts.editLast ? { role: 'user', content: text } : history[lastUserIdx]
      history = history.slice(0, lastUserIdx)
    }
    const runId = ++streamRunRef.current
    const runConversationId = conv.id
    const runKind = convKind
    const isVisibleRun = () =>
      streamRunRef.current === runId &&
      conversationKindForView(viewRef.current) === runKind &&
      activeRef.current?.id === runConversationId
    const updateVisibleConversation = (next: Conversation) => {
      if (!isVisibleRun()) return
      activeRef.current = next
      setActive(next)
    }
    setStreaming(true)

    let onEvent: (ev: StreamEvent) => void
    let body: Parameters<typeof api.streamChat>[0]
    let paintFlush: () => void = () => {}

    if (pattern === 'group_chat') {
      // One message per AI, all shown as "thinking…" up front. The backend runs
      // participants in parallel from the same transcript snapshot, then the
      // next user turn includes the full room transcript.
      const aiMsgs: Record<string, Message> = {}
      let roundSources: Message['sources']
      const order: string[] = [...participants]
      participants.forEach((p) => { aiMsgs[p] = { role: 'assistant', content: '', model_id: p, pending: true } })
      const render = () =>
        {
          const next = { ...conv, messages: [...history, userMsg, ...order.map((s) => structuredClone(aiMsgs[s]))] }
          updateVisibleConversation(next)
        }
      const paint = throttledPaint(render)
      paintFlush = paint.flush
      render()
      onEvent = (ev) => {
        if (ev.type === 'status' && ev.data?.phase === 'sources') {
          roundSources = ev.data.sources as Message['sources']
          Object.values(aiMsgs).forEach((msg) => { msg.sources = roundSources })
          paint.flush()
          return
        }
        if (ev.type === 'status' && ev.data?.phase === 'usage') {
          const usage = ev.data.usage as Message['usage']
          Object.entries(aiMsgs).forEach(([source, msg]) => {
            const sourceUsage = usage?.sources?.[source]
            if (sourceUsage && usage) {
              msg.usage = {
                ...usage,
                output_tokens_est: sourceUsage.output_tokens_est ?? usage.output_tokens_est,
                total_tokens_est: usage.input_tokens_est + (sourceUsage.output_tokens_est ?? 0),
                input_tokens: sourceUsage.input_tokens,
                output_tokens: sourceUsage.output_tokens,
                total_tokens: sourceUsage.total_tokens,
                estimated: sourceUsage.estimated ?? true,
                usage_source: sourceUsage.estimated === false ? 'provider' : 'estimate',
                sources: { [source]: sourceUsage },
              }
            }
          })
          paint.flush()
          return
        }
        if (ev.type === 'done') {
          if (aiMsgs[ev.source]) {
            aiMsgs[ev.source].pending = false
            paint.flush()
          }
          return
        }
        if (ev.type !== 'token' && ev.type !== 'error') return
        if (!aiMsgs[ev.source]) {
          aiMsgs[ev.source] = { role: 'assistant', content: '', model_id: ev.source, sources: roundSources }
          order.push(ev.source)
        }
        aiMsgs[ev.source].pending = false
        if (ev.type === 'token') aiMsgs[ev.source].content += ev.text
        else { aiMsgs[ev.source].content += `⚠ ${ev.text}`; aiMsgs[ev.source].model_id = '__error__' }
        if (ev.type === 'token') paint.schedule()
        else paint.flush()
      }
      body = {
        conversation_id: conv.id, model_id: primaryModel, content: text, pattern_id: 'group_chat', participants,
        use_web: useWeb || undefined,
        use_docs: useDocs || undefined,
        doc_tags: useDocs && selectedDocTags.length ? selectedDocTags : undefined,
        fetch_urls: fetchUrls.length ? fetchUrls : undefined,
        use_memory: useSecondMind || undefined,
        memory_mode: memoryMode,
        memory_turns: memoryTurns,
        compact_now: compactNext || undefined,
        compact_model: compactModel.trim() || undefined,
      }
    } else {
      const assistant: Message = { role: 'assistant', content: '', model_id: primaryModel }
      if (panelPattern) assistant.council = blankCouncil(members, judge, memberRoles)
      const render = () => {
        const next = { ...conv, messages: [...history, userMsg, structuredClone(assistant)] }
        updateVisibleConversation(next)
      }
      const paint = throttledPaint(render)
      paintFlush = paint.flush
      render()
      onEvent = (ev) => {
        if (ev.type === 'status' && ev.data?.phase === 'sources') {
          assistant.sources = ev.data.sources as Message['sources']
        } else if (ev.type === 'status' && ev.data?.phase === 'usage') {
          assistant.usage = ev.data.usage as Message['usage']
        } else if (ev.type === 'status' && ev.data?.phase === 'tool_calls') {
          assistant.tool_calls = ev.data.tool_calls as Message['tool_calls']
        } else if (ev.type === 'error') { assistant.content += `⚠ ${ev.text}`; assistant.model_id = '__error__' }
        else if (panelPattern && assistant.council) applyCouncilEvent(assistant.council, ev)
        else if (ev.type === 'token') assistant.content += ev.text
        if (ev.type === 'token') paint.schedule()
        else paint.flush()
      }
      body = {
        conversation_id: conv.id, model_id: primaryModel, content: text, pattern_id: pattern,
        members: panelPattern ? members : undefined,
        judge: panelPattern ? judge : undefined,
        member_roles: panelPattern && members.some((m) => memberRoles[m])
          ? Object.fromEntries(members.map((m, i) => [String(i), memberRoles[m]]).filter(([, r]) => r))
          : undefined,
        use_web: useWeb || undefined,
        use_docs: useDocs || undefined,
        doc_tags: useDocs && selectedDocTags.length ? selectedDocTags : undefined,
        fetch_urls: fetchUrls.length ? fetchUrls : undefined,
        use_memory: useSecondMind || undefined,
        memory_mode: memoryMode,
        memory_turns: memoryTurns,
        compact_now: compactNext || undefined,
        compact_model: compactModel.trim() || undefined,
        regenerate: opts.regenerate || undefined,
        edit_last: opts.editLast || undefined,
        tool_calling: toolCallingAvailable && toolCalling || undefined,
        tool_mode: toolCallingAvailable && toolCalling ? 'read_only' : undefined,
        tool_calling_max_steps: toolCallingAvailable && toolCalling ? toolCallingMaxSteps : undefined,
        mcp_tools: toolCallingAvailable && toolCalling ? mcpToolSelection ?? undefined : undefined,
      }
    }
    const attachmentIds = attachments.map((a) => a.server_id).filter((id): id is string => Boolean(id))
    if (attachmentIds.length) body.attachments = attachmentIds

    const abort = new AbortController()
    streamAbortRef.current = abort
    try {
      await api.streamChat(body, onEvent, abort.signal)
    } catch (e) {
      // A user-initiated Stop keeps the partial answer; it's not an error.
      if ((e as Error).name === 'AbortError') return
      if (isVisibleRun()) {
        setActive((prev) => {
          if (!prev || prev.id !== runConversationId) return prev
          const errorMessage: Message = { role: 'assistant', content: `⚠ ${(e as Error).message}`, model_id: '__error__' }
          const next = { ...prev, messages: [...(prev.messages ?? []), errorMessage] }
          activeRef.current = next
          return next
        })
      }
    } finally {
      paintFlush()
      if (streamAbortRef.current === abort) streamAbortRef.current = null
      const stillCurrentRun = streamRunRef.current === runId
      const stillSameKind = conversationKindForView(viewRef.current) === runKind
      if (compactNext && stillCurrentRun) setCompactNext(false)
      if (stillCurrentRun) setStreaming(false)
      if (stillSameKind) await refreshConversations(runKind)
      if (isVisibleRun()) {
        const queue = [...queuedRef.current]
        let nextQueued: QueuedChatMessage | undefined
        while (queue.length && !nextQueued) {
          const candidate = queue.shift()
          if (candidate?.content.trim()) nextQueued = candidate
        }
        setQueue(queue)
        if (nextQueued) {
          window.setTimeout(() => { void send(nextQueued.content, nextQueued.attachments) }, 0)
        }
      }
    }
  }

  const toolsControl = (
    <ChatToolsPopover
      useDocs={useDocs}
      setUseDocs={setUseDocs}
      ragTags={ragTags}
      selectedDocTags={selectedDocTags}
      setSelectedDocTags={setSelectedDocTags}
      useWeb={useWeb}
      setUseWeb={setUseWeb}
      useSecondMind={useSecondMind}
      setUseSecondMind={setUseSecondMind}
      fetchUrls={fetchUrls}
      setFetchUrls={setFetchUrls}
      memoryMode={memoryMode}
      setMemoryMode={setMemoryMode}
      memoryTurns={memoryTurns}
      setMemoryTurns={setMemoryTurns}
      compactNext={compactNext}
      setCompactNext={setCompactNext}
      compactModel={compactModel}
      setCompactModel={setCompactModel}
      toolCalling={toolCalling}
      setToolCalling={setToolCalling}
      toolCallingMaxSteps={toolCallingMaxSteps}
      setToolCallingMaxSteps={setToolCallingMaxSteps}
      toolCallingAvailable={toolCallingAvailable}
      mcpTools={mcpTools}
      mcpToolSelection={mcpToolSelection}
      setMcpToolSelection={setMcpToolSelection}
      models={chatModels}
    />
  )

  const selectedModel = models.find((m) => m.id === modelId)

  return (
    <TooltipProvider delayDuration={300}>
    <div className="flex h-full w-full flex-col overflow-hidden">
      <FirstRunBanner onFixed={() => { void refreshModels() }} />
      <div className="flex min-h-0 w-full flex-1 overflow-hidden">
      <NavRail
        view={view}
        onNavigate={navigate}
        downloadCount={Object.keys(dl.active).length}
      />

      <div className="flex h-full min-w-0 flex-1">
      <Suspense fallback={<div className="flex h-full min-w-0 flex-1 items-center justify-center text-sm text-muted-foreground">Loading…</div>}>
      {view === 'models' ? (
        <ModelsPage onChanged={() => { void refreshModels() }} />
      ) : view === 'workflows' ? (
        <WorkflowsPage />
      ) : view === 'agent' ? (
        <AgentPage />
      ) : view === 'compare' ? (
        <ComparePage models={chatModels} />
      ) : view === 'research' ? (
        <ResearchPage models={chatModels} />
      ) : view === 'knowledge' ? (
        <RagPage onChanged={() => { void refreshRagTags() }} />
      ) : view === 'memory' ? (
        <MemoryPage />
      ) : view === 'voices' ? (
        <VoicesPage />
      ) : view === 'dev' ? (
        <DevPage />
      ) : view === 'settings' ? (
        <SettingsPage onSaved={() => { void refreshModels() }} />
      ) : (
        <div className="flex h-full min-w-0 flex-1">
          <ConversationList
            conversations={conversations}
            kind={convKind ?? undefined}
            activeId={active?.id ?? null}
            onSelect={openConversation}
            onNew={newChat}
            onDelete={deleteChat}
          />
          <main className="flex min-w-0 flex-1 flex-col">
            <header className="flex flex-wrap items-center gap-3 border-b border-border px-5 py-3 max-lg:px-4">
              {view === 'chat' ? (
                <>
                  <ModelSelector
                    value={modelId || ''}
                    onChange={pickModel}
                    models={chatModels}
                    placeholder="Select a model"
                    className="w-full sm:w-[300px]"
                  />
                  <Select value={chatMode} onValueChange={(value) => setChatMode(value as ChatMode)}>
                    <SelectTrigger className="w-full sm:w-[190px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="single_chat">Single</SelectItem>
                      <SelectItem value="solo_performance">Solo panel</SelectItem>
                      <SelectItem value="self_refine">Self-refine</SelectItem>
                    </SelectContent>
                  </Select>
                  <PersonaPopover
                    conversation={active}
                    onSaved={(next) => { activeRef.current = next; setActive(next) }}
                  />
                  <span className="text-sm text-muted-foreground">
                    {selectedModel ? `${selectedModel.provider} · ${selectedModel.type}` : 'no model selected'}
                  </span>
                </>
              ) : view === 'group' ? (
                <>
                  <Button variant="outline" onClick={() => setShowParticipants(true)}>
                    In the room ({participants.length})
                  </Button>
                  <ParticipantPicker
                    open={showParticipants} onOpenChange={setShowParticipants}
                    title="Group room" models={chatModels}
                    selected={participants} onToggle={toggleParticipant}
                  />
                </>
              ) : (
                <>
                  <Button variant="outline" onClick={() => setShowParticipants(true)}>
                    Members ({members.length}) · judge {judge.split('/').pop()?.split(':')[0] || '—'}
                  </Button>
                  <Select value={panelMode} onValueChange={(value) => setPanelMode(value as PanelMode)}>
                    <SelectTrigger className="w-full sm:w-[170px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="council">Council</SelectItem>
                      <SelectItem value="debate">Debate</SelectItem>
                    </SelectContent>
                  </Select>
                  <ParticipantPicker
                    open={showParticipants} onOpenChange={setShowParticipants}
                    title="Council panel" models={chatModels}
                    selected={members} onToggle={toggleMember}
                    judge={judge} onJudge={setJudge}
                  />
                  <CouncilPersonasPopover
                    members={members}
                    roles={personaRoles}
                    memberRoles={memberRoles}
                    setMemberRoles={setMemberRoles}
                  />
                </>
              )}
            </header>

            <ChatView
              conversation={active}
              streaming={streaming}
              canSend={canSend}
              onSend={send}
              onStop={stopStreaming}
              onRegenerate={pattern !== 'group_chat' ? regenerateLast : undefined}
              onEditLast={pattern !== 'group_chat' ? editLastUserMessage : undefined}
              modelSupportsVision={(() => {
                const m = models.find((x) => x.id === primaryModel)
                if (!m) return undefined
                return Boolean(m.vision || m.route_tags?.includes('vision'))
              })()}
              toolsControl={toolsControl}
              queuedMessages={queuedMessages}
              onUpdateQueuedMessage={updateQueuedMessage}
              onCancelQueuedMessage={cancelQueuedMessage}
            />
          </main>
        </div>
      )}
      </Suspense>
      </div>
      </div>

      <Toaster />
    </div>
    </TooltipProvider>
  )
}

// --- council helpers --------------------------------------------------------

// Mirror of the backend's patterns/base.seat_labels: duplicate member ids get
// ' #2', ' #3' seat suffixes so each seat keeps its own stream in the panel.
function seatLabels(ids: string[]): string[] {
  const counts: Record<string, number> = {}
  return ids.map((id) => {
    counts[id] = (counts[id] ?? 0) + 1
    return counts[id] === 1 ? id : `${id} #${counts[id]}`
  })
}

function blankCouncil(members: string[], judge: string, roles: Record<string, string> = {}): CouncilState {
  const seats = seatLabels(members)
  return {
    phase: 'members',
    memberOrder: seats,
    judgeId: judge,
    members: Object.fromEntries(seats.map((seat, i) => [seat, { text: '', status: 'streaming' as const, role: roles[members[i]] || undefined }])),
    judge: { text: '', status: 'streaming' },
  }
}

function applyCouncilEvent(c: CouncilState, ev: StreamEvent) {
  if (ev.type === 'status') {
    if (ev.data.phase === 'members' || ev.data.phase === 'debate_answers') {
      c.memberOrder = (ev.data.members as string[]) ?? c.memberOrder
      c.judgeId = (ev.data.judge as string) ?? c.judgeId
    } else if (ev.data.phase === 'debate_critiques') {
      c.phase = 'critique'
    } else if (ev.data.phase === 'critique') {
      const member = c.members[ev.source]
      const critique = typeof ev.data.critique === 'string' ? ev.data.critique.trim() : ''
      if (member && critique) {
        member.text += `${member.text ? '\n\n' : ''}Critique:\n${critique}`
      }
    } else if (ev.data.phase === 'judge') {
      c.phase = 'judge'
    }
    return
  }
  const target = ev.source === 'judge' ? c.judge : c.members[ev.source]
  if (!target) return
  if (ev.type === 'token') target.text += ev.text
  else if (ev.type === 'done') {
    target.status = 'done'
    if (ev.source === 'judge') c.phase = 'done'
  } else if (ev.type === 'error') {
    target.status = 'error'
    target.text += `${target.text ? '\n' : ''}⚠ ${ev.text}`
  }
}
