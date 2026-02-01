import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import type { Conversation, Message, Model } from './types'
import { Sidebar } from './components/Sidebar'
import { ChatView } from './components/ChatView'
import { SettingsModal } from './components/SettingsModal'
import './App.css'

const LAST_MODEL_KEY = 'ai-directive:last-model'

export default function App() {
  const [models, setModels] = useState<Model[]>([])
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [active, setActive] = useState<Conversation | null>(null)
  const [modelId, setModelId] = useState<string>(() => localStorage.getItem(LAST_MODEL_KEY) ?? '')
  const [streaming, setStreaming] = useState(false)
  const [showSettings, setShowSettings] = useState(false)

  const availableModels = useMemo(() => models.filter((m) => m.available), [models])

  // Initial load.
  useEffect(() => {
    void refreshModels()
    void refreshConversations()
  }, [])

  // Default the model picker to the first available model once models load.
  useEffect(() => {
    if (!modelId && availableModels.length) setModelId(availableModels[0].id)
  }, [availableModels, modelId])

  async function refreshModels() {
    setModels(await api.models())
  }
  async function refreshConversations() {
    setConversations(await api.conversations())
  }

  async function openConversation(id: number) {
    const conv = await api.conversation(id)
    setActive(conv)
    if (conv.model_id) setModelId(conv.model_id)
  }

  function newChat() {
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

  async function send(text: string) {
    if (!modelId || streaming) return

    // Ensure a real conversation exists (the "New chat" placeholder has id -1).
    let conv = active
    if (!conv || conv.id < 0) {
      conv = await api.createConversation(modelId)
      conv.messages = []
    }

    const userMsg: Message = { role: 'user', content: text }
    const assistantMsg: Message = { role: 'assistant', content: '', model_id: modelId }
    const baseMessages = [...(conv.messages ?? []), userMsg, assistantMsg]
    setActive({ ...conv, messages: baseMessages })
    setStreaming(true)

    let acc = ''
    const update = (content: string, err = false) => {
      setActive((prev) => {
        if (!prev) return prev
        const msgs = [...(prev.messages ?? [])]
        msgs[msgs.length - 1] = { role: 'assistant', content, model_id: err ? '__error__' : modelId }
        return { ...prev, messages: msgs }
      })
    }

    try {
      await api.streamChat({ conversation_id: conv.id, model_id: modelId, content: text }, (ev) => {
        if (ev.type === 'token') {
          acc += ev.text
          update(acc)
        } else if (ev.type === 'error') {
          update(`⚠ ${ev.text}`, true)
        }
      })
    } catch (e) {
      update(`⚠ ${(e as Error).message}`, true)
    } finally {
      setStreaming(false)
      await refreshConversations() // pick up the auto-generated title
    }
  }

  const selectedModel = models.find((m) => m.id === modelId)

  return (
    <div className="app">
      <Sidebar
        conversations={conversations}
        activeId={active?.id ?? null}
        onSelect={openConversation}
        onNew={newChat}
        onDelete={deleteChat}
        onOpenSettings={() => setShowSettings(true)}
      />
      <main className="main">
        <header className="topbar">
          <select
            className="model-picker"
            value={modelId}
            onChange={(e) => pickModel(e.target.value)}
          >
            <optgroup label="Local (Ollama)">
              {models.filter((m) => m.type === 'local').map((m) => (
                <option key={m.id} value={m.id}>{m.label}</option>
              ))}
              {models.every((m) => m.type !== 'local') && (
                <option disabled>no local models — start Ollama</option>
              )}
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
        </header>

        <ChatView
          conversation={active}
          streaming={streaming}
          canSend={Boolean(modelId)}
          onSend={send}
        />
      </main>

      {showSettings && (
        <SettingsModal
          onClose={() => setShowSettings(false)}
          onSaved={() => { void refreshModels() }}
        />
      )}
    </div>
  )
}
