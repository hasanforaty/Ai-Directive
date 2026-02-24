import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import type { Model } from '../types'

interface Props {
  models: Model[] // available models only
  members: string[]
  judge: string
  onToggleMember: (id: string) => void
  onJudge: (id: string) => void
}

// A selectable model chip — shared shape between Council (panel) and Group (room).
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

export function CouncilControls({ models, members, judge, onToggleMember, onJudge }: Props) {
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
      <div className="flex items-center gap-2">
        <span className="text-sm text-muted-foreground">Panel ({members.length})</span>
        <div className="flex flex-wrap gap-1.5">
          {models.length === 0 && (
            <span className="text-sm text-muted-foreground">No available models — add a key or start Ollama.</span>
          )}
          {models.map((m) => (
            <ModelChip key={m.id} label={m.label} on={members.includes(m.id)} onClick={() => onToggleMember(m.id)} />
          ))}
        </div>
      </div>
      <div className="flex items-center gap-2">
        <span className="text-sm text-muted-foreground">Judge</span>
        <Select value={judge || undefined} onValueChange={onJudge}>
          <SelectTrigger className="w-[180px]">
            <SelectValue placeholder="Select judge" />
          </SelectTrigger>
          <SelectContent>
            {models.map((m) => (
              <SelectItem key={m.id} value={m.id}>{m.label}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </div>
  )
}
