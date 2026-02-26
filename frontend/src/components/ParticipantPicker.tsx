import { useState } from 'react'
import { Check } from 'lucide-react'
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
// Reuses ModelChip as the toggle and (for Council) lets you mark the judge.
export function ParticipantPicker({ open, onOpenChange, title, models, selected, onToggle, judge, onJudge }: Props) {
  const [q, setQ] = useState('')
  const filtered = models.filter((m) => m.label.toLowerCase().includes(q.toLowerCase()))
  const hasJudge = judge !== undefined && !!onJudge

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {selected.length} selected{hasJudge ? ` · judge: ${(judge || '').split('/').pop()?.split(':')[0] || '—'}` : ''}
          </DialogDescription>
        </DialogHeader>

        <Input placeholder="Search models…" value={q} onChange={(e) => setQ(e.target.value)} />

        <ScrollArea className="max-h-72">
          <div className="flex flex-wrap gap-1.5 p-1">
            {models.length === 0 && (
              <p className="text-sm text-muted-foreground">No available models — add a key or start Ollama.</p>
            )}
            {models.length > 0 && filtered.length === 0 && (
              <p className="text-sm text-muted-foreground">No models match “{q}”.</p>
            )}
            {filtered.map((m) => (
              <ModelChip key={m.id} label={m.label} on={selected.includes(m.id)} onClick={() => onToggle(m.id)} />
            ))}
          </div>
        </ScrollArea>

        {hasJudge && (
          <div className="flex items-center gap-2 border-t border-border pt-3">
            <span className="text-sm text-muted-foreground">Judge</span>
            <Select value={judge || undefined} onValueChange={onJudge}>
              <SelectTrigger className="flex-1"><SelectValue placeholder="Pick a judge" /></SelectTrigger>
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
