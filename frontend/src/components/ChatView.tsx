import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { ChevronLeft, ChevronRight, Columns2, Download, Rows3, SendHorizontal, Users } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { downloadConversationMarkdown } from '@/lib/exportMarkdown'
import type { Conversation, Message } from '../types'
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

type MessageItem =
  | { kind: 'single'; message: Message; index: number; key: string }
  | { kind: 'group'; messages: { message: Message; index: number }[]; key: string }

function buildItems(messages: Message[]): MessageItem[] {
  const items: MessageItem[] = []
  let i = 0
  while (i < messages.length) {
    const m = messages[i]
    if (m.role !== 'assistant' || m.council) {
      items.push({ kind: 'single', message: m, index: i, key: `m-${i}` })
      i += 1
      continue
    }

    const run: { message: Message; index: number }[] = []
    let j = i
    while (j < messages.length && messages[j].role === 'assistant' && !messages[j].council) {
      run.push({ message: messages[j], index: j })
      j += 1
    }

    if (run.length > 1 && i > 0 && messages[i - 1].role === 'user') {
      items.push({ kind: 'group', messages: run, key: `g-${i}` })
    } else {
      run.forEach((entry) => items.push({ kind: 'single', message: entry.message, index: entry.index, key: `m-${entry.index}` }))
    }
    i = j
  }
  return items
}

function GroupRound({ messages, streaming }: { messages: { message: Message; index: number }[]; streaming: boolean }) {
  const [selected, setSelected] = useState(0)
  const [compare, setCompare] = useState(false)
  const selectedIndex = Math.min(selected, Math.max(0, messages.length - 1))
  const selectedMessage = messages[selectedIndex]

  function move(delta: number) {
    setSelected((i) => (i + delta + messages.length) % messages.length)
  }

  function renderReply(entry: { message: Message; index: number }, compact = false) {
    const m = entry.message
    const isError = m.model_id === '__error__'
    const active = streaming && !isError
    return (
      <div className={cn(
        'rounded-lg border p-3',
        isError ? 'border-red-900/60 bg-red-950/40 text-red-300' : 'border-border bg-card',
      )}>
        <div className="mb-1.5 flex items-center gap-1.5 text-xs text-muted-foreground">
          <Users className="size-3.5" />
          {m.model_id && !isError ? m.model_id : 'assistant'}
        </div>
        <div className={cn('leading-relaxed', compact && 'text-sm')}>
          {renderBody(m.role, m.model_id, m.content, active, Boolean(m.pending))}
        </div>
      </div>
    )
  }

  return (
    <div className="rounded-xl border border-border bg-secondary/40 p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5 text-sm font-medium">
            <Users className="size-4 text-primary" />
            Group round
          </div>
          <div className="text-xs text-muted-foreground">{messages.length} participant replies</div>
        </div>
        <div className="flex items-center gap-1.5">
          <Button variant={compare ? 'secondary' : 'default'} size="sm" className="gap-1.5" onClick={() => setCompare(false)}>
            <Rows3 className="size-3.5" />
            Branch
          </Button>
          <Button variant={compare ? 'default' : 'secondary'} size="sm" className="gap-1.5" onClick={() => setCompare(true)}>
            <Columns2 className="size-3.5" />
            Compare
          </Button>
        </div>
      </div>

      {compare ? (
        <div className="grid gap-2.5 [grid-template-columns:repeat(auto-fit,minmax(220px,1fr))]">
          {messages.map((entry) => <div key={entry.index}>{renderReply(entry, true)}</div>)}
        </div>
      ) : selectedMessage ? (
        <>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <Button variant="secondary" size="icon-sm" onClick={() => move(-1)} disabled={messages.length <= 1} title="Previous reply">
              <ChevronLeft className="size-4" />
            </Button>
            <div className="min-w-0 flex-1 text-xs text-muted-foreground">
              {selectedIndex + 1} of {messages.length} · <span className="text-foreground">{selectedMessage.message.model_id}</span>
            </div>
            <Button variant="secondary" size="icon-sm" onClick={() => move(1)} disabled={messages.length <= 1} title="Next reply">
              <ChevronRight className="size-4" />
            </Button>
          </div>
          {renderReply(selectedMessage)}
          <div className="mt-2 flex flex-wrap gap-1">
            {messages.map((entry, i) => (
              <button
                key={entry.index}
                onClick={() => setSelected(i)}
                aria-pressed={i === selectedIndex}
                className={cn(
                  'rounded-full border px-2 py-0.5 text-[11px] outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring',
                  i === selectedIndex
                    ? 'border-primary bg-primary/15 text-foreground'
                    : 'border-border bg-card text-muted-foreground hover:text-foreground',
                )}
              >
                {i + 1}
              </button>
            ))}
          </div>
        </>
      ) : null}
    </div>
  )
}

export function ChatView({ conversation, streaming, canSend, onSend }: Props) {
  const [input, setInput] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const lastCountRef = useRef(0)
  const messages = conversation?.messages ?? []
  const items = buildItems(messages)
  const canExport = Boolean(conversation && messages.length > 0)

  // Keep the latest message in view. Token streaming uses instant scrolling so
  // frequent updates do not queue smooth-scroll animations.
  useEffect(() => {
    const countChanged = messages.length !== lastCountRef.current
    lastCountRef.current = messages.length
    bottomRef.current?.scrollIntoView({
      block: 'end',
      behavior: streaming || !countChanged ? 'auto' : 'smooth',
    })
  }, [messages, streaming])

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
      <div
        ref={scrollRef}
        role="log"
        aria-live="polite"
        aria-relevant="additions text"
        aria-busy={streaming}
        className="flex flex-1 flex-col gap-6 overflow-y-auto p-6 max-lg:p-4"
      >
        {messages.length === 0 && (
          <div className="m-auto max-w-md text-center text-muted-foreground">
            <h1 className="mb-2 text-2xl font-semibold text-foreground">Start a conversation</h1>
            <p className="text-sm leading-relaxed">
              Pick a model above and ask anything. Local and cloud models share this one window.
            </p>
          </div>
        )}
        {items.map((item) => {
          if (item.kind === 'group') {
            return (
              <div key={item.key} className="mx-auto w-full max-w-3xl">
                <GroupRound messages={item.messages} streaming={streaming} />
              </div>
            )
          }
          const m = item.message
          const i = item.index
          const isUser = m.role === 'user'
          const isError = m.model_id === '__error__'
          const label = isUser ? 'You' : (m.model_id && !isError ? m.model_id : 'assistant')
          return (
            <div key={item.key} className="mx-auto w-full max-w-3xl">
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

      <div className="flex items-end gap-2.5 border-t border-border p-4 max-lg:p-3">
        <Textarea
          value={input}
          placeholder={canSend ? 'Message… (Enter to send, Shift+Enter for newline)' : 'Select a model first'}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          disabled={!canSend}
          aria-label="Message"
          aria-disabled={!canSend}
          rows={2}
          className="max-h-48 min-h-11 flex-1 resize-none"
        />
        <Button
          type="button"
          variant="outline"
          onClick={() => conversation && downloadConversationMarkdown(conversation)}
          disabled={!canExport}
          aria-label="Export conversation as Markdown"
          size="lg"
          className="gap-2"
        >
          <Download className="size-4" />
          <span className="max-sm:hidden">Export</span>
        </Button>
        <Button onClick={submit} disabled={!canSend || streaming || !input.trim()} aria-busy={streaming} size="lg" className="gap-2">
          <SendHorizontal className="size-4" />
          {streaming ? 'Sending…' : 'Send'}
        </Button>
      </div>
    </div>
  )
}
