import { useEffect, useRef, useState } from 'react'
import type { DragEvent, KeyboardEvent, ReactNode } from 'react'
import {
  AlertTriangle, BookOpen, CheckCircle2, Columns2, Download, File, FileImage, FileText, Globe, Loader2,
  MessagesSquare, Paperclip, Pencil, RefreshCw, SendHorizontal, Square, Users, Wrench, X,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { downloadConversationMarkdown } from '@/lib/exportMarkdown'
import type { ChatAttachment, ChatToolCall, Conversation, GroundingSource, Message, UsageTelemetry } from '../types'
import { api } from '../api'
import { CouncilMessage } from './CouncilMessage'
import { Collapsible } from './Collapsible'
import { CitationSourcesProvider } from './Markdown'
import { ReadAloudButton } from './ReadAloudButton'

interface Props {
  conversation: Conversation | null
  streaming: boolean
  canSend: boolean
  onSend: (text: string, attachments?: ChatAttachment[]) => void
  onStop?: () => void
  onRegenerate?: () => void
  /** Rerun the turn with the last user message replaced by `text` (edit_last). */
  onEditLast?: (text: string) => void
  /** Whether the selected model can see images (undefined = unknown). */
  modelSupportsVision?: boolean
  toolsControl?: ReactNode
  queuedMessages?: { id: number; content: string; attachments: ChatAttachment[] }[]
  onUpdateQueuedMessage?: (id: number, content: string) => void
  onCancelQueuedMessage?: (id: number) => void
}

type AttachmentDraft = ChatAttachment & { file: File }
const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024

function formatBytes(size: number) {
  if (size < 1024) return `${size} B`
  const kb = size / 1024
  if (kb < 1024) return `${kb.toFixed(kb >= 10 ? 0 : 1)} KB`
  const mb = kb / 1024
  return `${mb.toFixed(mb >= 10 ? 0 : 1)} MB`
}

function attachmentIcon(a: Pick<ChatAttachment, 'kind' | 'type'>) {
  if (a.kind === 'image') return <FileImage className="size-4 text-primary" />
  if (a.type.includes('pdf') || a.type.startsWith('text/')) return <FileText className="size-4 text-muted-foreground" />
  return <File className="size-4 text-muted-foreground" />
}

function AttachmentList({ attachments }: { attachments?: ChatAttachment[] }) {
  if (!attachments?.length) return null
  return (
    <div className="mt-3 grid gap-2 whitespace-normal sm:grid-cols-2">
      {attachments.map((a) => (
        <div key={a.id} className="min-w-0 rounded-lg border border-border bg-background/45 p-2">
          {a.kind === 'image' && a.url ? (
            <div className="mb-2 overflow-hidden rounded-md border border-border bg-secondary">
              <img src={a.url} alt={a.name} className="max-h-44 w-full object-contain" />
            </div>
          ) : null}
          <div className="flex min-w-0 items-center gap-2">
            {attachmentIcon(a)}
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-medium">{a.name}</div>
              <div className="text-xs text-muted-foreground">{formatBytes(a.size)}</div>
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}

// User text and error notices stay plain; assistant answers render as markdown.
function renderBody(
  role: string,
  modelId: string | null | undefined,
  content: string,
  streamingLast: boolean,
  pending: boolean,
  sources?: GroundingSource[],
) {
  if (!content) {
    if (pending) return <span className="text-muted-foreground">◌ thinking…</span>
    return streamingLast ? <span className="animate-pulse text-primary">▍</span> : null
  }
  if (role === 'user' || modelId === '__error__') return content
  // Long answers collapse once finished; the streaming one stays open.
  return (
    <CitationSourcesProvider sources={sources}>
      <Collapsible text={content} active={streamingLast} />
    </CitationSourcesProvider>
  )
}

type MessageItem =
  | { kind: 'single'; message: Message; index: number; key: string }
  | { kind: 'group'; messages: { message: Message; index: number }[]; key: string }

function SourcesStrip({ sources }: { sources?: GroundingSource[] }) {
  if (!sources || sources.length === 0) return null
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
      {sources.map((s, i) => {
        if (s.kind === 'error') {
          return (
            <span key={i} className="inline-flex items-center gap-1 rounded-md border border-amber-900/60 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-300" title={s.text}>
              <AlertTriangle className="size-3" /> {s.title}
            </span>
          )
        }
        const Icon = s.kind === 'web' ? Globe : BookOpen
        const label = `${s.n ? `[${s.n}] ` : ''}${s.title}`
        const tip = s.kind === 'web' ? s.url : (s.text || s.source || '')
        const chip = (
          <span className="inline-flex max-w-[240px] items-center gap-1 rounded-md border border-border bg-secondary/60 px-2 py-0.5 text-[11px] text-muted-foreground hover:text-foreground" title={tip ?? ''}>
            <Icon className="size-3 shrink-0" /> <span className="truncate">{label}</span>
          </span>
        )
        return s.kind === 'web' && s.url
          ? <a key={i} href={s.url} target="_blank" rel="noreferrer">{chip}</a>
          : <span key={i}>{chip}</span>
      })}
    </div>
  )
}

function UsageStrip({ usage }: { usage?: UsageTelemetry }) {
  if (!usage) return null
  const totalTokens = usage.total_tokens ?? usage.total_tokens_est
  const inputTokens = usage.input_tokens ?? usage.input_tokens_est
  const outputTokens = usage.output_tokens ?? usage.output_tokens_est
  const exact = usage.estimated === false && usage.total_tokens != null
  const seconds = usage.duration_ms >= 1000
    ? `${(usage.duration_ms / 1000).toFixed(1)}s`
    : `${usage.duration_ms}ms`
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
      <span
        className="rounded-md border border-border bg-secondary/50 px-2 py-0.5"
        title={exact ? 'Provider-reported token usage.' : 'Estimated from streamed text when provider usage is unavailable.'}
      >
        {exact ? '' : '~'}{totalTokens} tokens
      </span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">
        in {inputTokens} · out {outputTokens}
      </span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{usage.usage_source ?? (exact ? 'provider' : 'estimate')}</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{seconds}</span>
    </div>
  )
}

function ToolTraceStrip({ toolCalls }: { toolCalls?: ChatToolCall[] }) {
  if (!toolCalls?.length) return null
  return (
    <div className="mt-1.5 space-y-1.5">
      {toolCalls.map((call) => {
        const isError = call.status === 'error'
        const isRunning = call.status === 'running'
        const Icon = isError ? AlertTriangle : isRunning ? Loader2 : CheckCircle2
        const preview = call.output || call.error || call.input || ''
        return (
          <div
            key={call.id}
            className={cn(
              'rounded-md border px-2 py-1.5 text-[11px]',
              isError ? 'border-amber-900/60 bg-amber-500/10 text-amber-200' : 'border-border bg-secondary/45 text-muted-foreground',
            )}
          >
            <div className="flex items-center gap-1.5">
              <Icon className={cn('size-3.5 shrink-0', isRunning && 'animate-spin')} />
              <Wrench className="size-3.5 shrink-0" />
              <span className="font-medium text-foreground">{call.tool}</span>
              <span className="rounded bg-background/60 px-1.5 py-0.5">{call.status}</span>
            </div>
            {preview ? (
              <div className="mt-1 line-clamp-2 break-words text-muted-foreground" title={preview}>
                {preview}
              </div>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}

function usageTokenTotal(usage: UsageTelemetry) {
  return usage.total_tokens ?? usage.total_tokens_est
}

function usageInputTotal(usage: UsageTelemetry) {
  return usage.input_tokens ?? usage.input_tokens_est
}

function usageOutputTotal(usage: UsageTelemetry) {
  return usage.output_tokens ?? usage.output_tokens_est
}

function conversationUsage(messages: Message[]) {
  const usages = messages.map((m) => m.usage).filter((u): u is UsageTelemetry => Boolean(u))
  if (!usages.length) return null
  const exactCount = usages.filter((u) => u.estimated === false && u.total_tokens != null).length
  return {
    total: usages.reduce((sum, u) => sum + usageTokenTotal(u), 0),
    input: usages.reduce((sum, u) => sum + usageInputTotal(u), 0),
    output: usages.reduce((sum, u) => sum + usageOutputTotal(u), 0),
    duration_ms: usages.reduce((sum, u) => sum + u.duration_ms, 0),
    source: exactCount === usages.length ? 'provider' : exactCount > 0 ? 'mixed' : 'estimate',
  }
}

function UsageSummary({ messages }: { messages: Message[] }) {
  const usage = conversationUsage(messages)
  if (!usage) return null
  const seconds = usage.duration_ms >= 1000
    ? `${(usage.duration_ms / 1000).toFixed(1)}s`
    : `${usage.duration_ms}ms`
  const approximate = usage.source !== 'provider'
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">Usage this chat</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{approximate ? '~' : ''}{usage.total} tokens</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">in {usage.input} · out {usage.output}</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{usage.source}</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{seconds}</span>
    </div>
  )
}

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

function messageHasError(message: Message) {
  if (message.model_id === '__error__') return true
  if (!message.council) return false
  if (message.council.judge.status === 'error') return true
  return Object.values(message.council.members).some((member) => member.status === 'error')
}

function activeTurnHasError(messages: Message[]) {
  const lastUserIndex = messages.findLastIndex((message) => message.role === 'user')
  const activeMessages = lastUserIndex >= 0 ? messages.slice(lastUserIndex + 1) : messages
  return activeMessages.some((message) => message.role === 'assistant' && messageHasError(message))
}

function pluralMessages(count: number) {
  return `${count} message${count === 1 ? '' : 's'}`
}

function GroupRound({ messages, streaming }: { messages: { message: Message; index: number }[]; streaming: boolean }) {
  const [compare, setCompare] = useState(false)

  function renderReply(entry: { message: Message; index: number }, compact = false) {
    const m = entry.message
    const isError = m.model_id === '__error__'
    const active = streaming && !isError
    return (
      <div className={cn(
        'rounded-lg border p-3 shadow-sm',
        isError ? 'border-red-900/60 bg-red-950/40 text-red-300' : 'border-border bg-background',
      )}>
        <div className="mb-1.5 flex items-center gap-1.5 text-xs text-muted-foreground">
          <Users className="size-3.5" />
          {m.model_id && !isError ? m.model_id : 'assistant'}
        </div>
        <div className={cn('leading-relaxed', compact && 'text-sm')}>
          {renderBody(m.role, m.model_id, m.content, active, Boolean(m.pending), m.sources)}
        </div>
        <SourcesStrip sources={m.sources} />
        <UsageStrip usage={m.usage} />
      </div>
    )
  }

  return (
    <div className="rounded-xl border border-border bg-secondary/25 p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5 text-sm font-medium">
            <MessagesSquare className="size-4 text-primary" />
            Group round
          </div>
          <div className="text-xs text-muted-foreground">{messages.length} participant replies</div>
        </div>
        <div className="flex items-center gap-1.5">
          <Button variant={compare ? 'secondary' : 'default'} size="sm" className="gap-1.5" onClick={() => setCompare(false)}>
            <MessagesSquare className="size-3.5" />
            Room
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
      ) : (
        <div className="space-y-2.5">
          {messages.map((entry) => <div key={entry.index}>{renderReply(entry)}</div>)}
        </div>
      )}
    </div>
  )
}

export function ChatView({
  conversation,
  streaming,
  canSend,
  onSend,
  onStop,
  onRegenerate,
  onEditLast,
  modelSupportsVision,
  toolsControl,
  queuedMessages = [],
  onUpdateQueuedMessage,
  onCancelQueuedMessage,
}: Props) {
  const [input, setInput] = useState('')
  const [attachments, setAttachments] = useState<AttachmentDraft[]>([])
  const [dragDepth, setDragDepth] = useState(0)
  const scrollRef = useRef<HTMLDivElement>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const lastCountRef = useRef(0)
  const wasStreamingRef = useRef(false)
  const [liveStatus, setLiveStatus] = useState('Ready to start a conversation.')
  const messages = conversation?.messages ?? []
  const items = buildItems(messages)
  const canExport = Boolean(conversation && messages.length > 0)
  const dragging = dragDepth > 0
  const attachmentError = attachments.find((a) => a.status === 'error')?.error
  const waitingOnAttachments = attachments.some((a) => a.status !== 'ready')
  const queuedCount = queuedMessages.length
  const hasActiveError = activeTurnHasError(messages)
  const lastUserIdx = messages.findLastIndex((message) => message.role === 'user')

  // Inline "edit the last user message": Save reruns the turn with the new
  // text via onEditLast (v1 edits text only — attachments are dropped).
  const [editingLast, setEditingLast] = useState(false)
  const [editDraft, setEditDraft] = useState('')
  useEffect(() => {
    setEditingLast(false)
  }, [conversation?.id, streaming])
  function saveEdit() {
    const text = editDraft.trim()
    if (!text || !onEditLast) return
    setEditingLast(false)
    onEditLast(text)
  }

  // Cold model loads mean seconds of dead air with no tokens; after 5s of
  // streaming with no assistant text yet, say why instead of staying silent.
  const lastMessage = messages[messages.length - 1]
  const awaitingFirstToken =
    streaming && (!lastMessage || lastMessage.role === 'user' || !lastMessage.content)
  const [slowStartTimedOut, setSlowStartTimedOut] = useState(false)
  useEffect(() => {
    if (!streaming) {
      setSlowStartTimedOut(false)
      return
    }
    const t = window.setTimeout(() => setSlowStartTimedOut(true), 5000)
    return () => clearTimeout(t)
  }, [streaming])
  const slowStart = slowStartTimedOut && awaitingFirstToken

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

  useEffect(() => {
    if (hasActiveError) {
      setLiveStatus(streaming ? 'Response error while generating.' : 'Response error.')
      wasStreamingRef.current = streaming
      return
    }
    if (streaming) {
      const queued = queuedCount > 0 ? ` ${pluralMessages(queuedCount)} queued.` : ''
      setLiveStatus(`Generating response.${queued}`)
      wasStreamingRef.current = true
      return
    }
    if (queuedCount > 0) {
      setLiveStatus(`${pluralMessages(queuedCount)} queued.`)
      wasStreamingRef.current = false
      return
    }
    if (wasStreamingRef.current) {
      setLiveStatus('Response complete.')
      wasStreamingRef.current = false
      return
    }
    setLiveStatus(messages.length > 0 ? 'Conversation ready.' : 'Ready to start a conversation.')
  }, [hasActiveError, messages.length, queuedCount, streaming])

  function addFiles(files: FileList | File[]) {
    const next = Array.from(files)
    if (!next.length) return
    setAttachments((current) => [
      ...current,
      ...next.map((file) => {
        const kind = file.type.startsWith('image/') ? 'image' as const : 'file' as const
        const tooLarge = file.size > MAX_ATTACHMENT_BYTES
        return {
          id: crypto.randomUUID(),
          file,
          name: file.name,
          size: file.size,
          type: file.type || 'application/octet-stream',
          kind,
          status: tooLarge ? 'error' as const : 'uploading' as const,
          error: tooLarge ? 'Attachment is larger than 10 MB.' : undefined,
          url: kind === 'image' ? URL.createObjectURL(file) : undefined,
        }
      }),
    ])
    next.forEach((file) => {
      if (file.size > MAX_ATTACHMENT_BYTES) return
      void api.uploadChatAttachment(file).then((uploaded) => {
        setAttachments((current) => current.map((a) => {
          if (a.file !== file) return a
          return { ...a, ...uploaded, id: a.id, url: a.url, status: 'ready' }
        }))
      }).catch((e) => {
        setAttachments((current) => current.map((a) => (
          a.file === file ? { ...a, status: 'error', error: (e as Error).message } : a
        )))
      })
    })
  }

  function removeAttachment(id: string) {
    setAttachments((current) => {
      const removed = current.find((a) => a.id === id)
      if (removed?.url) URL.revokeObjectURL(removed.url)
      return current.filter((a) => a.id !== id)
    })
  }

  function submit() {
    const text = input.trim()
    if (!text || !canSend) return
    if (waitingOnAttachments) return
    const sentAttachments = attachments.map(({ file: _file, ...attachment }) => attachment)
    onSend(text, sentAttachments)
    setInput('')
    setAttachments([])
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  function onDragEnter(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragDepth((depth) => depth + 1)
  }

  function onDragOver(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
  }

  function onDragLeave(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragDepth((depth) => Math.max(0, depth - 1))
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragDepth(0)
    addFiles(e.dataTransfer.files)
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div role="status" aria-live="polite" aria-atomic="true" className="sr-only">
        {liveStatus}
      </div>
      <div
        ref={scrollRef}
        role="region"
        aria-label="Conversation transcript"
        className="flex flex-1 flex-col gap-6 overflow-y-auto p-6 max-lg:p-4"
      >
        {messages.length === 0 && (
          <div className="m-auto w-full max-w-xl text-center text-muted-foreground">
            <h1 className="mb-2 text-2xl font-semibold text-foreground">Start a conversation</h1>
            <p className="text-sm leading-relaxed">
              Pick a model above and ask anything. Local and cloud models share this one window.
            </p>
          </div>
        )}
        <UsageSummary messages={messages} />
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
              ) : isUser && editingLast && i === lastUserIdx ? (
                <div className="rounded-xl bg-[var(--user)] px-3.5 py-3">
                  <Textarea
                    value={editDraft}
                    onChange={(e) => setEditDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault()
                        saveEdit()
                      }
                      if (e.key === 'Escape') setEditingLast(false)
                    }}
                    autoFocus
                    aria-label="Edit your message"
                    className="min-h-16 bg-background/60"
                  />
                  <div className="mt-2 flex items-center justify-end gap-1.5">
                    <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => setEditingLast(false)}>
                      Cancel
                    </Button>
                    <Button type="button" size="sm" className="h-7 px-2 text-xs" onClick={saveEdit} disabled={!editDraft.trim()}>
                      Save
                    </Button>
                  </div>
                </div>
              ) : (
                <div
                  className={cn(
                    'whitespace-pre-wrap rounded-xl px-3.5 py-3 leading-relaxed',
                    isError && 'border border-red-900/60 bg-red-950/40 text-red-300',
                    !isError && isUser && 'bg-[var(--user)]',
                    !isError && !isUser && 'border border-border bg-card',
                  )}
                >
                  <div>{renderBody(m.role, m.model_id, m.content, streaming && i === messages.length - 1, Boolean(m.pending), m.sources)}</div>
                  <AttachmentList attachments={m.attachments} />
                </div>
              )}
              <SourcesStrip sources={m.sources} />
              <ToolTraceStrip toolCalls={m.tool_calls} />
              <UsageStrip usage={m.usage} />
              {!isUser && !isError && !m.council && !m.pending && m.content?.trim() && !(streaming && i === messages.length - 1) && (
                <ReadAloudButton text={m.content} />
              )}
              {onRegenerate && !streaming && !m.pending && !isUser && i === messages.length - 1 && (
                <div className="mt-1.5">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={onRegenerate}
                    className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                    aria-label="Regenerate this answer"
                  >
                    <RefreshCw className="size-3.5" />
                    Regenerate
                  </Button>
                </div>
              )}
              {onEditLast && !streaming && isUser && i === lastUserIdx && !editingLast && (
                <div className="mt-1.5">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setEditDraft(m.content)
                      setEditingLast(true)
                    }}
                    className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                    aria-label="Edit your last message"
                  >
                    <Pencil className="size-3.5" />
                    Edit
                  </Button>
                </div>
              )}
            </div>
          )
        })}
        <div ref={bottomRef} />
      </div>

      <div
        className={cn(
          'relative border-t border-border p-4 transition-colors max-lg:p-3',
          dragging && 'bg-primary/10',
        )}
        onDragEnter={onDragEnter}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
      >
        {dragging && (
          <div className="pointer-events-none absolute inset-2 z-10 flex items-center justify-center rounded-lg border border-dashed border-primary bg-background/80 text-sm font-medium text-primary backdrop-blur-sm">
            Drop files to attach
          </div>
        )}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          onChange={(e) => {
            if (e.target.files) addFiles(e.target.files)
            e.target.value = ''
          }}
        />
        {attachments.length > 0 && (
          <div className="mb-3 flex flex-wrap gap-2">
            {attachments.map((a) => (
              <div key={a.id} className="flex max-w-full items-center gap-2 rounded-md border border-border bg-card px-2.5 py-1.5 text-sm">
                {attachmentIcon(a)}
                <span className="max-w-52 truncate">{a.name}</span>
                <span className="shrink-0 text-xs text-muted-foreground">{formatBytes(a.size)}</span>
                {a.status === 'uploading' && <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" />}
                {a.status === 'error' && <AlertTriangle className="size-3.5 shrink-0 text-red-300" />}
                <span className={cn(
                  'shrink-0 text-xs',
                  a.status === 'error' ? 'text-red-300' : 'text-muted-foreground',
                )}>
                  {a.status === 'ready' ? 'ready' : a.status}
                </span>
                <button
                  type="button"
                  aria-label={`Remove ${a.name}`}
                  className="rounded-sm text-muted-foreground hover:text-red-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={() => removeAttachment(a.id)}
                >
                  <X className="size-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}
        {attachmentError && (
          <div className="mb-3 rounded-md border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">
            {attachmentError}
          </div>
        )}
        {modelSupportsVision === false && attachments.some((a) => a.kind === 'image') && (
          <div className="mb-3 rounded-md border border-amber-900/60 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
            The selected model can't see images — it will only get the file name. Pick a model tagged “vision”.
          </div>
        )}
        {slowStart && (
          <div className="mb-3 animate-pulse px-1 text-xs text-muted-foreground">
            Waiting for the model — it may be loading into memory. The first reply after a pause can take 10–30&nbsp;s.
          </div>
        )}
        {queuedMessages.length > 0 && (
          <div className="mb-3 space-y-2 rounded-lg border border-primary/40 bg-primary/10 p-2.5">
            <div className="mb-2 flex items-center justify-between gap-2">
              <div className="text-xs font-medium text-primary">
                Queued {queuedMessages.length} message{queuedMessages.length === 1 ? '' : 's'}
              </div>
              <div className="text-[11px] text-muted-foreground">Sent in order</div>
            </div>
            {queuedMessages.map((message, index) => (
              <div key={message.id} className="rounded-md border border-border bg-background/65 p-2">
                <div className="mb-1.5 flex items-center justify-between gap-2">
                  <div className="text-[11px] font-medium text-muted-foreground">#{index + 1}</div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => onCancelQueuedMessage?.(message.id)}
                    aria-label={`Cancel queued message ${index + 1}`}
                  >
                    <X className="size-3.5" />
                  </Button>
                </div>
                <Textarea
                  value={message.content}
                  onChange={(e) => onUpdateQueuedMessage?.(message.id, e.target.value)}
                  rows={2}
                  aria-label={`Queued message ${index + 1}`}
                  className="max-h-36 min-h-10 resize-none bg-background/70"
                />
                {message.attachments.length > 0 && (
                  <div className="mt-2 text-xs text-muted-foreground">
                    {message.attachments.length} attachment{message.attachments.length === 1 ? '' : 's'} queued
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
        <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-end gap-2 sm:flex sm:gap-2.5">
          <Button
            type="button"
            variant="outline"
            onClick={() => fileInputRef.current?.click()}
            disabled={!canSend}
            aria-label="Attach files"
            title="Attach files"
            size="lg"
            className="order-1 shrink-0"
          >
            <Paperclip className="size-4" />
          </Button>
          <Textarea
            value={input}
            placeholder={canSend ? 'Message… (Enter to send, Shift+Enter for newline)' : 'Select a model first'}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            disabled={!canSend}
            aria-label="Message"
            aria-disabled={!canSend}
            rows={2}
            className="order-2 max-h-48 min-h-11 min-w-0 resize-none sm:flex-1"
          />
          {toolsControl && (
            <div className="order-4 col-span-2 min-w-0 sm:order-3 [&>button]:h-11 [&>button]:w-full sm:[&>button]:w-auto">
              {toolsControl}
            </div>
          )}
          <Button
            type="button"
            variant="outline"
            onClick={() => conversation && downloadConversationMarkdown(conversation)}
            disabled={!canExport}
            aria-label="Export conversation as Markdown"
            size="lg"
            className="order-5 shrink-0 gap-2 sm:order-4"
          >
            <Download className="size-4" />
            <span className="max-sm:hidden">Export</span>
          </Button>
          {streaming && onStop && (
            <Button
              type="button"
              variant="destructive"
              onClick={onStop}
              size="lg"
              aria-label="Stop generating"
              className="order-2 shrink-0 gap-2 sm:order-4"
            >
              <Square className="size-4" />
              <span className="max-sm:hidden">Stop</span>
            </Button>
          )}
          <Button
            onClick={submit}
            disabled={!canSend || !input.trim() || waitingOnAttachments}
            aria-busy={streaming}
            size="lg"
            className="order-3 shrink-0 gap-2 sm:order-5"
          >
            <SendHorizontal className="size-4" />
            {streaming ? 'Queue' : 'Send'}
          </Button>
        </div>
      </div>
    </div>
  )
}
