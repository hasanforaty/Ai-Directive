export type View = 'chat' | 'council' | 'group' | 'agent' | 'workflows' | 'models'

const PAGES: { id: View; label: string; hint: string }[] = [
  { id: 'chat', label: 'Chat', hint: 'Talk to one model' },
  { id: 'council', label: 'Council', hint: 'Many models, one judge' },
  { id: 'group', label: 'Group', hint: 'AIs discuss together' },
  { id: 'agent', label: 'Agent', hint: 'Reasons & uses tools' },
  { id: 'workflows', label: 'Workflows', hint: 'Chain AI + code steps' },
  { id: 'models', label: 'Models', hint: 'Install & manage models' },
]

interface Props {
  view: View
  onNavigate: (v: View) => void
  onOpenSettings: () => void
  downloadCount?: number
}

export function NavRail({ view, onNavigate, onOpenSettings, downloadCount = 0 }: Props) {
  return (
    <aside className="nav-rail">
      <div className="brand">AI Directive</div>
      <nav className="rail-nav">
        {PAGES.map((p) => (
          <button
            key={p.id}
            className={`rail-btn ${view === p.id ? 'active' : ''}`}
            onClick={() => onNavigate(p.id)}
          >
            <span className="rail-label">
              {p.label}
              {p.id === 'models' && downloadCount > 0 && (
                <span className="rail-badge" title={`${downloadCount} downloading`}>{downloadCount}</span>
              )}
            </span>
            <span className="rail-hint">{p.hint}</span>
          </button>
        ))}
      </nav>
      <button className="settings-btn" onClick={onOpenSettings}>⚙ Settings</button>
    </aside>
  )
}
