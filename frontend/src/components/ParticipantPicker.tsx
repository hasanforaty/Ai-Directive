import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import type { Model } from '../types'
import { ModelMultiList, ModelSelector, shortModelId } from './ModelSelector'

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
  models: Model[]
  selected: string[]
  onToggle: (id: string) => void
  judge?: string                  // Council only — omit for Group
  onJudge?: (id: string) => void
}

// A searchable model checklist in a dialog, opened from a compact header button.
// Shows dense provider/type grouped rows and (for Council) lets you mark the judge.
export function ParticipantPicker({ open, onOpenChange, title, models, selected, onToggle, judge, onJudge }: Props) {
  const hasJudge = judge !== undefined && !!onJudge

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {selected.length} selected{hasJudge ? ` · judge: ${shortModelId(judge || '') || '—'}` : ''}
          </DialogDescription>
        </DialogHeader>

        <ModelMultiList models={models} selected={selected} onToggle={onToggle} />

        {hasJudge && (
          <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
            <span className="text-sm text-muted-foreground">Judge</span>
            <ModelSelector
              value={judge || ''}
              onChange={onJudge}
              models={models}
              placeholder="Pick a judge"
              className="min-w-0 flex-1"
            />
          </div>
        )}

        <DialogFooter>
          <Button onClick={() => onOpenChange(false)}>Done</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
