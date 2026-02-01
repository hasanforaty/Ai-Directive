import type { Model } from '../types'

interface Props {
  models: Model[] // available models only
  members: string[]
  judge: string
  onToggleMember: (id: string) => void
  onJudge: (id: string) => void
}

export function CouncilControls({ models, members, judge, onToggleMember, onJudge }: Props) {
  return (
    <div className="council-controls">
      <div className="cc-section">
        <span className="cc-label">Panel ({members.length})</span>
        <div className="cc-members">
          {models.length === 0 && <span className="cc-hint">No available models — add a key or start Ollama.</span>}
          {models.map((m) => (
            <label key={m.id} className={`cc-chip ${members.includes(m.id) ? 'on' : ''}`}>
              <input
                type="checkbox"
                checked={members.includes(m.id)}
                onChange={() => onToggleMember(m.id)}
              />
              {m.label}
            </label>
          ))}
        </div>
      </div>
      <div className="cc-section">
        <span className="cc-label">Judge</span>
        <select value={judge} onChange={(e) => onJudge(e.target.value)} className="cc-judge">
          {models.map((m) => (
            <option key={m.id} value={m.id}>{m.label}</option>
          ))}
        </select>
      </div>
    </div>
  )
}
