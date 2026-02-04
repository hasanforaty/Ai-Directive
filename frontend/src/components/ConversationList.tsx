import type { Conversation } from '../types'

interface Props {
  conversations: Conversation[]
  activeId: number | null
  onSelect: (id: number) => void
  onNew: () => void
  onDelete: (id: number) => void
}

// The per-page conversation panel (used by Chat and Council pages).
export function ConversationList({ conversations, activeId, onSelect, onNew, onDelete }: Props) {
  return (
    <aside className="conv-panel">
      <button className="new-chat" onClick={onNew}>+ New conversation</button>
      <nav className="conv-list">
        {conversations.length === 0 && <p className="empty-hint">No conversations yet.</p>}
        {conversations.map((c) => (
          <div
            key={c.id}
            className={`conv-item ${c.id === activeId ? 'active' : ''}`}
            onClick={() => onSelect(c.id)}
          >
            <span className="conv-title">{c.title || 'Untitled'}</span>
            <button
              className="conv-del"
              title="Delete"
              onClick={(e) => { e.stopPropagation(); onDelete(c.id) }}
            >
              ×
            </button>
          </div>
        ))}
      </nav>
    </aside>
  )
}
