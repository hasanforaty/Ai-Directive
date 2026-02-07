import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import type { Conversation } from '../types'
import { CouncilMessage } from './CouncilMessage'
import { Collapsible } from './Collapsible'

interface Props {
  conversation: Conversation | null
  streaming: boolean
  canSend: boolean
  onSend: (text: string) => void
}

// User text and error notices stay plain; assistant answers render as markdown.
function renderBody(role: string, modelId: string | null | undefined, content: string, streamingLast: boolean, pending: boolean) {
  if (!content) {
    if (pending) return <span className="muted">◌ thinking…</span>
    return streamingLast ? <span className="cursor">▍</span> : null
  }
  if (role === 'user' || modelId === '__error__') return content
  // Long answers collapse once finished; the streaming one stays open.
  return <Collapsible text={content} active={streamingLast} />
}

export function ChatView({ conversation, streaming, canSend, onSend }: Props) {
  const [input, setInput] = useState('')
  const bottomRef = useRef<HTMLDivElement>(null)
  const messages = conversation?.messages ?? []

  // Keep the latest message in view as tokens stream in.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  function submit() {
    const text = input.trim()
    if (!text || !canSend || streaming) return
    onSend(text)
    setInput('')
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  return (
    <div className="chat">
      <div className="messages">
        {messages.length === 0 && (
          <div className="welcome">
            <h1>Start a conversation</h1>
            <p>Pick a model above and ask anything. Local and cloud models share this one window.</p>
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role} ${m.model_id === '__error__' ? 'error' : ''}`}>
            <div className="msg-role">{m.role === 'user' ? 'You' : (m.model_id && m.model_id !== '__error__' ? m.model_id : 'assistant')}</div>
            {m.council ? (
              <CouncilMessage council={m.council} />
            ) : (
              <div className="msg-body">
                {renderBody(m.role, m.model_id, m.content,
                  streaming && i === messages.length - 1, Boolean(m.pending))}
              </div>
            )}
          </div>
        ))}
        <div ref={bottomRef} />
      </div>

      <div className="composer">
        <textarea
          value={input}
          placeholder={canSend ? 'Message… (Enter to send, Shift+Enter for newline)' : 'Select a model first'}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          disabled={!canSend}
          rows={2}
        />
        <button onClick={submit} disabled={!canSend || streaming || !input.trim()}>
          {streaming ? '…' : 'Send'}
        </button>
      </div>
    </div>
  )
}
