import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import { useDownloads } from './downloadStore'
import type { ChatAttachment, Conversation, CouncilState, Message, Model, StreamEvent } from './types'
import { NavRail } from './components/NavRail'
import type { View } from './components/NavRail'
import { ConversationList } from './components/ConversationList'
import { ChatView } from './components/ChatView'
import { SettingsPage } from './components/SettingsPage'
import { ParticipantPicker } from './components/ParticipantPicker'
import { BookOpen, Globe, SlidersHorizontal } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Switch } from '@/components/ui/switch'
import { ModelsPage } from './components/ModelsPage'
import { WorkflowsPage } from './components/WorkflowsPage'
import { AgentPage } from './components/AgentPage'
import { RagPage } from './components/RagPage'
import { FirstRunBanner } from './components/FirstRunBanner'
import { ModelSelector } from './components/ModelSelector'
import { DevPage } from './components/DevPage'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import './App.css'

const LAST_MODEL_KEY = 'ai-directive:last-model'

function ChatToolsPopover({
  useDocs,
  setUseDocs,
  useWeb,
  setUseWeb,
}: {
  useDocs: boolean
  setUseDocs: (value: boolean) => void
  useWeb: boolean
  setUseWeb: (value: boolean) => void
}) {
  const activeCount = Number(useDocs) + Number(useWeb)
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button size="sm" variant={activeCount ? 'default' : 'outline'} className="gap-1.5">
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
        <div className="space-y-1">
          <label className="flex cursor-pointer items-center justify-between gap-3 rounded-md px-2 py-2 hover:bg-accent">
            <span className="flex min-w-0 items-center gap-2">
              <BookOpen className="size-4 shrink-0 text-primary" />
              <span className="min-w-0">
                <span className="block text-sm font-medium">Documents</span>
                <span className="block truncate text-xs text-muted-foreground">Ground the turn in Knowledge</span>
              </span>
            </span>
            <Switch checked={useDocs} onCheckedChange={setUseDocs} />
          </label>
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
        </div>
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
  const [judge, setJudge] = useState<string>('')
  const [participants, setParticipants] = useState<string[]>([])
  const [streaming, setStreaming] = useState(false)
  const [showParticipants, setShowParticipants] = useState(false)
  const [useWeb, setUseWeb] = useState(false)
  const [useDocs, setUseDocs] = useState(false)
  const [view, setView] = useState<View>('chat')
  const dl = useDownloads()

  // The active page decides which interaction pattern a turn uses.
  const pattern = view === 'council' ? 'council' : view === 'group' ? 'group_chat' : 'single_chat'
  // Chat-capable only: embedding models (chat === false) can't do completions.
  const chatModels = useMemo(() => models.filter((m) => m.chat), [models])
  const availableModels = useMemo(() => chatModels.filter((m) => m.available), [chatModels])
  useEffect(() => {
    void refreshModels()
    void refreshConversations()
  }, [])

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
  const convKind = view === 'council' ? 'council' : view === 'group' ? 'group' : 'chat'

  async function refreshModels() { setModels(await api.models()) }
  async function refreshConversations(kind: string = convKind) {
    setConversations(await api.conversations(kind))
  }

  // Switch pages: show that page's own conversations, and don't carry an open
  // chat into council (or vice-versa).
  function navigate(v: View) {
    setView(v)
    if (v === 'chat' || v === 'council' || v === 'group') {
      setActive(null)
      void refreshConversations(v === 'council' ? 'council' : v === 'group' ? 'group' : 'chat')
    }
  }

  async function openConversation(id: number) {
    const conv = await api.conversation(id)
    setActive(conv)
    if (conv.model_id) setModelId(conv.model_id)
  }

  function newChat() {
    setActive({ id: -1, title: 'New conversation', model_id: modelId || null, created_at: 0, messages: [] })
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

  function toggleMember(id: string) {
    setMembers((prev) => (prev.includes(id) ? prev.filter((m) => m !== id) : [...prev, id]))
  }
  function toggleParticipant(id: string) {
    setParticipants((prev) => (prev.includes(id) ? prev.filter((m) => m !== id) : [...prev, id]))
  }

  const canSend =
    pattern === 'single_chat' ? Boolean(modelId)
      : pattern === 'group_chat' ? participants.length >= 1
      : members.length >= 1 && Boolean(judge)

  const primaryModel = pattern === 'council' ? judge
    : pattern === 'group_chat' ? (participants[0] ?? modelId) : modelId

  async function send(text: string, attachments: ChatAttachment[] = []) {
    if (!canSend || streaming) return

    let conv = active
    if (!conv || conv.id < 0) {
      conv = await api.createConversation(primaryModel, convKind)
      conv.messages = []
    }
    const history = conv.messages ?? []
    const userMsg: Message = { role: 'user', content: text, attachments: attachments.length ? attachments : undefined }
    setStreaming(true)

    let onEvent: (ev: StreamEvent) => void
    let body: Parameters<typeof api.streamChat>[0]

    if (pattern === 'group_chat') {
      // One message per AI, all shown as "thinking…" up front. The backend runs
      // participants in parallel from the same transcript snapshot, then the
      // next user turn includes the full room transcript.
      const aiMsgs: Record<string, Message> = {}
      let roundSources: Message['sources']
      const order: string[] = [...participants]
      participants.forEach((p) => { aiMsgs[p] = { role: 'assistant', content: '', model_id: p, pending: true } })
      const render = () =>
        setActive({ ...conv, messages: [...history, userMsg, ...order.map((s) => structuredClone(aiMsgs[s]))] })
      render()
      onEvent = (ev) => {
        if (ev.type === 'status' && ev.data?.phase === 'sources') {
          roundSources = ev.data.sources as Message['sources']
          Object.values(aiMsgs).forEach((msg) => { msg.sources = roundSources })
          render()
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
          render()
          return
        }
        if (ev.type === 'done') {
          if (aiMsgs[ev.source]) {
            aiMsgs[ev.source].pending = false
            render()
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
        render()
      }
      body = {
        conversation_id: conv.id, model_id: primaryModel, content: text, pattern_id: 'group_chat', participants,
        use_web: useWeb || undefined,
        use_docs: useDocs || undefined,
      }
    } else {
      const assistant: Message = { role: 'assistant', content: '', model_id: primaryModel }
      if (pattern === 'council') assistant.council = blankCouncil(members, judge)
      const render = () => setActive({ ...conv, messages: [...history, userMsg, structuredClone(assistant)] })
      render()
      onEvent = (ev) => {
        if (ev.type === 'status' && ev.data?.phase === 'sources') {
          assistant.sources = ev.data.sources as Message['sources']
        } else if (ev.type === 'status' && ev.data?.phase === 'usage') {
          assistant.usage = ev.data.usage as Message['usage']
        } else if (pattern === 'council' && assistant.council) applyCouncilEvent(assistant.council, ev)
        else if (ev.type === 'token') assistant.content += ev.text
        else if (ev.type === 'error') { assistant.content += `⚠ ${ev.text}`; assistant.model_id = '__error__' }
        render()
      }
      body = {
        conversation_id: conv.id, model_id: primaryModel, content: text, pattern_id: pattern,
        members: pattern === 'council' ? members : undefined,
        judge: pattern === 'council' ? judge : undefined,
        use_web: useWeb || undefined,
        use_docs: useDocs || undefined,
      }
    }
    const attachmentIds = attachments.map((a) => a.server_id).filter((id): id is string => Boolean(id))
    if (attachmentIds.length) body.attachments = attachmentIds

    try {
      await api.streamChat(body, onEvent)
    } catch (e) {
      setActive((prev) => prev
        ? { ...prev, messages: [...(prev.messages ?? []), { role: 'assistant', content: `⚠ ${(e as Error).message}`, model_id: '__error__' }] }
        : prev)
    } finally {
      setStreaming(false)
      await refreshConversations()
    }
  }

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
      {view === 'models' ? (
        <ModelsPage onChanged={() => { void refreshModels() }} />
      ) : view === 'workflows' ? (
        <WorkflowsPage />
      ) : view === 'agent' ? (
        <AgentPage />
      ) : view === 'knowledge' ? (
        <RagPage />
      ) : view === 'dev' ? (
        <DevPage />
      ) : view === 'settings' ? (
        <SettingsPage onSaved={() => { void refreshModels() }} />
      ) : (
        <div className="flex h-full min-w-0 flex-1">
          <ConversationList
            conversations={conversations}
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
                  <span className="text-sm text-muted-foreground">
                    {selectedModel ? `${selectedModel.provider} · ${selectedModel.type}` : 'no model selected'}
                  </span>
                  <div className="ml-auto">
                    <ChatToolsPopover useDocs={useDocs} setUseDocs={setUseDocs} useWeb={useWeb} setUseWeb={setUseWeb} />
                  </div>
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
                  <div className="ml-auto">
                    <ChatToolsPopover useDocs={useDocs} setUseDocs={setUseDocs} useWeb={useWeb} setUseWeb={setUseWeb} />
                  </div>
                </>
              ) : (
                <>
                  <Button variant="outline" onClick={() => setShowParticipants(true)}>
                    Members ({members.length}) · judge {judge.split('/').pop()?.split(':')[0] || '—'}
                  </Button>
                  <ParticipantPicker
                    open={showParticipants} onOpenChange={setShowParticipants}
                    title="Council panel" models={chatModels}
                    selected={members} onToggle={toggleMember}
                    judge={judge} onJudge={setJudge}
                  />
                  <div className="ml-auto">
                    <ChatToolsPopover useDocs={useDocs} setUseDocs={setUseDocs} useWeb={useWeb} setUseWeb={setUseWeb} />
                  </div>
                </>
              )}
            </header>

            <ChatView conversation={active} streaming={streaming} canSend={canSend} onSend={send} />
          </main>
        </div>
      )}
      </div>
      </div>

      <Toaster />
    </div>
    </TooltipProvider>
  )
}

// --- council helpers --------------------------------------------------------

function blankCouncil(members: string[], judge: string): CouncilState {
  return {
    phase: 'members',
    memberOrder: members,
    judgeId: judge,
    members: Object.fromEntries(members.map((m) => [m, { text: '', status: 'streaming' as const }])),
    judge: { text: '', status: 'streaming' },
  }
}

function applyCouncilEvent(c: CouncilState, ev: StreamEvent) {
  if (ev.type === 'status') {
    if (ev.data.phase === 'members') {
      c.memberOrder = (ev.data.members as string[]) ?? c.memberOrder
      c.judgeId = (ev.data.judge as string) ?? c.judgeId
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
