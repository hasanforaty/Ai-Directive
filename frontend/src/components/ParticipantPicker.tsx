import { useState } from 'react'
import { Check, Cloud, Cpu, Search } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import type { Model } from '../types'

function shortId(id: string) {
  return id.split('/').pop()?.split(':')[0] ?? id
}

// A selectable model chip — shared by the Council panel and the Group room.
export function ModelChip({ label, on, onClick }: { label: string; on: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={on}
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-sm transition-colors',
        'outline-none focus-visible:ring-2 focus-visible:ring-ring',
        on
          ? 'border-primary bg-primary/15 text-foreground'
          : 'border-border bg-secondary text-muted-foreground hover:bg-accent hover:text-foreground',
      )}
    >
      {on && <Check className="size-3.5 text-primary" />}
      {label}
    </button>
  )
}

interface Props {
  open: boolean
  onOpenChange: (o: boolean) => void
  title: string
  models: Model[]                 // available models only
  selected: string[]
  onToggle: (id: string) => void
  judge?: string                  // Council only — omit for Group
  onJudge?: (id: string) => void
}

// A searchable model checklist in a dialog, opened from a compact header button.
// Shows dense provider/type grouped rows and (for Council) lets you mark the judge.
export function ParticipantPicker({ open, onOpenChange, title, models, selected, onToggle, judge, onJudge }: Props) {
  const [q, setQ] = useState('')
  const query = q.trim().toLowerCase()
  const filtered = models.filter((m) => {
    if (!query) return true
    return `${m.label} ${m.id} ${m.provider} ${m.type}`.toLowerCase().includes(query)
  })
  const hasJudge = judge !== undefined && !!onJudge
  const groups = [
    { key: 'local', label: 'Local', icon: Cpu, models: filtered.filter((m) => m.type === 'local') },
    { key: 'cloud', label: 'Cloud', icon: Cloud, models: filtered.filter((m) => m.type === 'cloud') },
  ].filter((g) => g.models.length > 0)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {selected.length} selected{hasJudge ? ` · judge: ${(judge || '').split('/').pop()?.split(':')[0] || '—'}` : ''}
          </DialogDescription>
        </DialogHeader>

        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="pl-9" placeholder="Search models…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>

        <ScrollArea className="max-h-80">
          <div className="space-y-4 p-1">
            {models.length === 0 && (
              <p className="text-sm text-muted-foreground">No available models — add a key or start Ollama.</p>
            )}
            {models.length > 0 && filtered.length === 0 && (
              <p className="text-sm text-muted-foreground">No models match “{q}”.</p>
            )}
            {groups.map((group) => {
              const Icon = group.icon
              return (
                <section key={group.key} className="space-y-1.5">
                  <div className="flex items-center gap-1.5 px-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    <Icon className="size-3.5" />
                    {group.label}
                  </div>
                  <div className="overflow-hidden rounded-lg border border-border">
                    {group.models.map((m) => {
                      const on = selected.includes(m.id)
                      const isJudge = hasJudge && judge === m.id
                      return (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => onToggle(m.id)}
                          aria-pressed={on}
                          className={cn(
                            'flex w-full items-center gap-3 border-b border-border px-3 py-2.5 text-left last:border-b-0',
                            'outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring',
                            on ? 'bg-primary/10 text-foreground' : 'bg-card text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                          )}
                        >
                          <span className={cn(
                            'flex size-5 shrink-0 items-center justify-center rounded border',
                            on ? 'border-primary bg-primary/20 text-primary' : 'border-border bg-secondary',
                          )}>
                            {on && <Check className="size-3.5" />}
                          </span>
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-sm font-medium">{m.label}</span>
                            <span className="block truncate text-xs text-muted-foreground">
                              {m.provider} · {shortId(m.id)}
                            </span>
                          </span>
                          {isJudge && (
                            <span className="shrink-0 rounded-full bg-primary/15 px-2 py-0.5 text-[11px] font-medium text-primary">
                              judge
                            </span>
                          )}
                        </button>
                      )
                    })}
                  </div>
                </section>
              )
            })}
          </div>
        </ScrollArea>

        {hasJudge && (
          <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
            <span className="text-sm text-muted-foreground">Judge</span>
            <Select value={judge || ''} onValueChange={onJudge}>
              <SelectTrigger className="min-w-0 flex-1"><SelectValue placeholder="Pick a judge" /></SelectTrigger>
              <SelectContent>
                {models.map((m) => <SelectItem key={m.id} value={m.id}>{m.label}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
        )}

        <DialogFooter>
          <Button onClick={() => onOpenChange(false)}>Done</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
