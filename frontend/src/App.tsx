import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import type { Conversation, CouncilState, Message, Model } from './types'
import { Sidebar } from './components/Sidebar'
import { ChatView } from './components/ChatView'
import { SettingsModal } from './components/SettingsModal'
import { CouncilControls } from './components/CouncilControls'
import { ModelsPage } from './components/ModelsPage'
import './App.css'

const LAST_MODEL_KEY = 'ai-directive:last-model'
type PatternId = 'single_chat' | 'council'
type View = 'chat' | 'models'

export default function App() {
  const [models, setModels] = useState<Model[]>([])
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [active, setActive] = useState<Conversation | null>(null)
  const [modelId, setModelId] = useState<string>(() => localStorage.getItem(LAST_MODEL_KEY) ?? '')
  const [pattern, setPattern] = useState<PatternId>('single_chat')
  const [members, setMembers] = useState<string[]>([])
  const [judge, setJudge] = useState<string>('')
  const [streaming, setStreaming] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [view, setView] = useState<View>('chat')

  const availableModels = useMemo(() => models.filter((m) => m.available), [models])

  useEffect(() => {
    void refreshModels()
    void refreshConversations()
  }, [])

  // Defaults once models load: single-chat model, council panel + judge.
  useEffect(() => {
    if (!availableModels.length) return
    if (!modelId) setModelId(availableModels[0].id)
    if (!members.length) setMembers(availableModels.slice(0, 2).map((m) => m.id))
    if (!judge) setJudge(availableModels[0].id)
  }, [availableModels]) // eslint-disable-line react-hooks/exhaustive-deps

  async function refreshModels() { setModels(await api.models()) }
  async function refreshConversations() { setConversations(await api.conversations()) }

  async function openConversation(id: number) {
    const conv = await api.conversation(id)
    setActive(conv)
    setView('chat')
    if (conv.model_id) setModelId(conv.model_id)
  }

  function newChat() {
    setView('chat')
    setActive({ id: -1, title: 'New chat', model_id: modelId || null, created_at: 0, messages: [] })
  }

  async function deleteChat(id: number) {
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

  const canSend =
    pattern === 'single_chat' ? Boolean(modelId) : members.length >= 1 && Boolean(judge)

  async function send(text: string) {
    if (!canSend || streaming) return

    let conv = active
    if (!conv || conv.id < 0) {
      conv = await api.createConversation(pattern === 'council' ? judge : modelId)
      conv.messages = []
    }

    const history = conv.messages ?? []
    const userMsg: Message = { role: 'user', content: text }
    // The assistant turn we mutate as events arrive, then snapshot into state.
    const assistant: Message = { role: 'assistant', content: '', model_id: pattern === 'council' ? judge : modelId }
    if (pattern === 'council') {
      assistant.council = blankCouncil(members, judge)
    }

    const render = () => {
      const snapshot: Message = structuredClone(assistant)
      setActive((prev) => (prev ? { ...prev, messages: [...history, userMsg, snapshot] } : prev))
    }
    render()
    setStreaming(true)

    const onEvent = (ev: import('./types').StreamEvent) => {
      if (pattern === 'council' && assistant.council) {
        applyCouncilEvent(assistant.council, ev)
      } else {
        if (ev.type === 'token') assistant.content += ev.text
        else if (ev.type === 'error') { assistant.content += `⚠ ${ev.text}`; assistant.model_id = '__error__' }
      }
      render()
    }

    try {
      await api.streamChat(
        {
          conversation_id: conv.id,
          model_id: pattern === 'council' ? judge : modelId,
          content: text,
          pattern_id: pattern,
          members: pattern === 'council' ? members : undefined,
          judge: pattern === 'council' ? judge : undefined,
        },
        onEvent,
      )
    } catch (e) {
      assistant.content += `⚠ ${(e as Error).message}`
      assistant.model_id = '__error__'
      render()
    } finally {
      setStreaming(false)
      await refreshConversations()
    }
  }

  const selectedModel = models.find((m) => m.id === modelId)

  return (
    <div className="app">
      <Sidebar
        view={view}
        onNavigate={setView}
        conversations={conversations}
        activeId={active?.id ?? null}
        onSelect={openConversation}
        onNew={newChat}
        onDelete={deleteChat}
        onOpenSettings={() => setShowSettings(true)}
      />
      {view === 'models' ? (
        <main className="main">
          <ModelsPage onChanged={() => { void refreshModels() }} />
        </main>
      ) : (
      <main className="main">
        <header className="topbar">
          <select className="pattern-picker" value={pattern} onChange={(e) => setPattern(e.target.value as PatternId)}>
            <option value="single_chat">Single chat</option>
            <option value="council">Council / judge</option>
          </select>

          {pattern === 'single_chat' ? (
            <>
              <select className="model-picker" value={modelId} onChange={(e) => pickModel(e.target.value)}>
                <optgroup label="Local (Ollama)">
                  {models.filter((m) => m.type === 'local').map((m) => (
                    <option key={m.id} value={m.id}>{m.label}</option>
                  ))}
                  {models.every((m) => m.type !== 'local') && <option disabled>no local models — start Ollama</option>}
                </optgroup>
                <optgroup label="Cloud">
                  {models.filter((m) => m.type === 'cloud').map((m) => (
                    <option key={m.id} value={m.id} disabled={!m.available}>
                      {m.label}{m.available ? '' : ' — add API key'}
                    </option>
                  ))}
                </optgroup>
              </select>
              <span className="model-tag">
                {selectedModel ? `${selectedModel.provider} · ${selectedModel.type}` : 'no model selected'}
              </span>
            </>
          ) : (
            <CouncilControls
              models={availableModels}
              members={members}
              judge={judge}
              onToggleMember={toggleMember}
              onJudge={setJudge}
            />
          )}
        </header>

        <ChatView conversation={active} streaming={streaming} canSend={canSend} onSend={send} />
      </main>
      )}

      {showSettings && (
        <SettingsModal onClose={() => setShowSettings(false)} onSaved={() => { void refreshModels() }} />
      )}
    </div>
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

function applyCouncilEvent(c: CouncilState, ev: import('./types').StreamEvent) {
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
