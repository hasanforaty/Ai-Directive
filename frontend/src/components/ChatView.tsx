import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { SendHorizontal } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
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
    if (pending) return <span className="text-muted-foreground">◌ thinking…</span>
    return streamingLast ? <span className="animate-pulse text-primary">▍</span> : null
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
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-1 flex-col gap-6 overflow-y-auto p-6">
        {messages.length === 0 && (
          <div className="m-auto max-w-md text-center text-muted-foreground">
            <h1 className="mb-2 text-2xl font-semibold text-foreground">Start a conversation</h1>
            <p className="text-sm leading-relaxed">
              Pick a model above and ask anything. Local and cloud models share this one window.
            </p>
          </div>
        )}
        {messages.map((m, i) => {
          const isUser = m.role === 'user'
          const isError = m.model_id === '__error__'
          const label = isUser ? 'You' : (m.model_id && !isError ? m.model_id : 'assistant')
          return (
            <div key={i} className="mx-auto w-full max-w-3xl">
              <div className="mb-1 text-xs lowercase text-muted-foreground">{label}</div>
              {m.council ? (
                <CouncilMessage council={m.council} />
              ) : (
                <div
                  className={cn(
                    'whitespace-pre-wrap rounded-xl px-3.5 py-3 leading-relaxed',
                    isError && 'border border-red-900/60 bg-red-950/40 text-red-300',
                    !isError && isUser && 'bg-[var(--user)]',
                    !isError && !isUser && 'border border-border bg-card',
                  )}
                >
                  {renderBody(m.role, m.model_id, m.content, streaming && i === messages.length - 1, Boolean(m.pending))}
                </div>
              )}
            </div>
          )
        })}
        <div ref={bottomRef} />
      </div>

      <div className="flex items-end gap-2.5 border-t border-border p-4">
        <Textarea
          value={input}
          placeholder={canSend ? 'Message… (Enter to send, Shift+Enter for newline)' : 'Select a model first'}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          disabled={!canSend}
          rows={2}
          className="max-h-48 min-h-11 flex-1 resize-none"
        />
        <Button onClick={submit} disabled={!canSend || streaming || !input.trim()} size="lg" className="gap-2">
          <SendHorizontal className="size-4" />
          {streaming ? 'Sending…' : 'Send'}
        </Button>
      </div>
    </div>
  )
}
