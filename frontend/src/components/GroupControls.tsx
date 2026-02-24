import { ModelChip } from './CouncilControls'
import type { Model } from '../types'

interface Props {
  models: Model[] // available models only
  participants: string[]
  onToggle: (id: string) => void
}

export function GroupControls({ models, participants, onToggle }: Props) {
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
      <div className="flex items-center gap-2">
        <span className="text-sm text-muted-foreground">In the room ({participants.length})</span>
        <div className="flex flex-wrap gap-1.5">
          {models.length === 0 && (
            <span className="text-sm text-muted-foreground">No available models — add a key or start Ollama.</span>
          )}
          {models.map((m) => (
            <ModelChip key={m.id} label={m.label} on={participants.includes(m.id)} onClick={() => onToggle(m.id)} />
          ))}
        </div>
      </div>
    </div>
  )
}
