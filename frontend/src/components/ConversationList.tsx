import { useEffect, useMemo, useState } from 'react'
import { MessageSquare, Plus, Search, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { api } from '../api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import type { Conversation, ConversationSearchHit } from '../types'

interface Props {
  conversations: Conversation[]
  activeId: number | null
  onSelect: (id: number) => void
  onNew: () => void
  onDelete: (id: number) => void
  /** Conversation kind for server-side content search (chat/council/group). */
  kind?: string
}

// Relative timestamps keep list rows scannable without eating width.
function relativeTime(epochSeconds: number): string {
  if (!epochSeconds) return ''
  const delta = Date.now() / 1000 - epochSeconds
  if (delta < 60) return 'now'
  if (delta < 3600) return `${Math.floor(delta / 60)}m`
  if (delta < 86400) return `${Math.floor(delta / 3600)}h`
  if (delta < 7 * 86400) return `${Math.floor(delta / 86400)}d`
  return new Date(epochSeconds * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

// The per-page conversation panel (used by Chat, Council and Group pages).
export function ConversationList({ conversations, activeId, onSelect, onNew, onDelete, kind }: Props) {
  const [query, setQuery] = useState('')
  const [contentHits, setContentHits] = useState<ConversationSearchHit[]>([])
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return conversations
    return conversations.filter((c) => (c.title || 'Untitled').toLowerCase().includes(q))
  }, [conversations, query])

  // Titles filter instantly above; message content searches server-side (FTS)
  // after a short debounce.
  useEffect(() => {
    const q = query.trim()
    if (q.length < 2) {
      setContentHits([])
      return
    }
    const t = window.setTimeout(() => {
      api.searchConversations(q, kind).then(setContentHits).catch(() => setContentHits([]))
    }, 300)
    return () => clearTimeout(t)
  }, [query, kind])
  const titleIds = new Set(filtered.map((c) => c.id))
  const messageHits = query.trim().length >= 2
    ? contentHits.filter((h) => !titleIds.has(h.conversation_id))
    : []

  return (
    <aside className="flex w-[240px] shrink-0 flex-col gap-3 border-r border-border bg-card p-3 max-lg:w-[72px]">
      <Button onClick={onNew} className="w-full justify-start gap-2 max-lg:justify-center max-lg:px-0" title="New conversation">
        <Plus className="size-4" />
        <span className="max-lg:hidden">New conversation</span>
      </Button>

      <div className="relative max-lg:hidden">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search history"
          aria-label="Search conversation history"
          className="h-8 pl-8 text-sm"
        />
      </div>

      <ScrollArea className="-mx-1 flex-1">
        <nav className="flex flex-col gap-0.5 px-1">
          {conversations.length === 0 && (
            <p className="px-2 py-4 text-sm text-muted-foreground max-lg:hidden">No conversations yet.</p>
          )}
          {conversations.length > 0 && filtered.length === 0 && messageHits.length === 0 && (
            <p className="px-2 py-4 text-sm text-muted-foreground max-lg:hidden">No matches.</p>
          )}
          {filtered.map((c) => {
            const active = c.id === activeId
            return (
              <div
                key={c.id}
                onClick={() => onSelect(c.id)}
                className={cn(
                  'group flex cursor-pointer items-center justify-between gap-1 rounded-md px-2.5 py-2 text-sm transition-colors max-lg:justify-center max-lg:px-0',
                  active ? 'bg-accent text-foreground' : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                )}
                title={c.title || 'Untitled'}
              >
                <MessageSquare className={cn('hidden size-4 shrink-0 max-lg:block', active && 'text-primary')} />
                <span className="min-w-0 flex-1 truncate max-lg:hidden" title={c.title || 'Untitled'}>{c.title || 'Untitled'}</span>
                <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground/70 max-lg:hidden">{relativeTime(c.created_at)}</span>
                <button
                  aria-label="Delete conversation"
                  className="shrink-0 rounded p-0.5 text-muted-foreground opacity-60 transition-opacity hover:text-red-400 hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100 max-lg:hidden"
                  onClick={(e) => { e.stopPropagation(); onDelete(c.id) }}
                >
                  <X className="size-3.5" />
                </button>
              </div>
            )
          })}
          {messageHits.length > 0 && (
            <div className="max-lg:hidden">
              <div className="px-2 pb-1 pt-3 text-[11px] font-medium uppercase tracking-wide text-muted-foreground/70">
                In messages
              </div>
              {messageHits.map((h) => (
                <div
                  key={`hit-${h.conversation_id}`}
                  onClick={() => onSelect(h.conversation_id)}
                  className={cn(
                    'group cursor-pointer rounded-md px-2.5 py-2 text-sm transition-colors',
                    h.conversation_id === activeId ? 'bg-accent text-foreground' : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                  )}
                  title={h.title || 'Untitled'}
                >
                  <div className="truncate">{h.title || 'Untitled'}</div>
                  <div className="truncate text-xs text-muted-foreground/80">{h.snippet}</div>
                </div>
              ))}
            </div>
          )}
        </nav>
      </ScrollArea>
    </aside>
  )
}
