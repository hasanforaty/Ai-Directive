import type { Model } from '../types'

interface Props {
  models: Model[] // available models only
  participants: string[]
  onToggle: (id: string) => void
}

export function GroupControls({ models, participants, onToggle }: Props) {
  return (
    <div className="council-controls">
      <div className="cc-section">
        <span className="cc-label">In the room ({participants.length})</span>
        <div className="cc-members">
          {models.length === 0 && <span className="cc-hint">No available models — add a key or start Ollama.</span>}
          {models.map((m) => (
            <label key={m.id} className={`cc-chip ${participants.includes(m.id) ? 'on' : ''}`}>
              <input type="checkbox" checked={participants.includes(m.id)} onChange={() => onToggle(m.id)} />
              {m.label}
            </label>
          ))}
        </div>
      </div>
    </div>
  )
}
