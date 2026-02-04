export type View = 'chat' | 'council' | 'models'

const PAGES: { id: View; label: string; hint: string }[] = [
  { id: 'chat', label: 'Chat', hint: 'Talk to one model' },
  { id: 'council', label: 'Council', hint: 'Many models, one judge' },
  { id: 'models', label: 'Models', hint: 'Install & manage models' },
]

interface Props {
  view: View
  onNavigate: (v: View) => void
  onOpenSettings: () => void
}

export function NavRail({ view, onNavigate, onOpenSettings }: Props) {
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
            <span className="rail-label">{p.label}</span>
            <span className="rail-hint">{p.hint}</span>
          </button>
        ))}
      </nav>
      <button className="settings-btn" onClick={onOpenSettings}>⚙ Settings</button>
    </aside>
  )
}
