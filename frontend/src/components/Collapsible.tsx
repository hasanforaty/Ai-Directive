import { useState } from 'react'
import { Markdown } from './Markdown'

// Render markdown that collapses to a short window when long, with a Show
// more/less toggle. While `active` (the answer is still streaming) it never
// collapses — you watch it grow, and it folds up once finished.
export function Collapsible({
  text, active = false, maxChars = 600, maxLines = 12, collapsedEm = 12,
}: {
  text: string
  active?: boolean
  maxChars?: number
  maxLines?: number
  collapsedEm?: number
}) {
  const [expanded, setExpanded] = useState(false)
  const longish = text.length > maxChars || text.split('\n').length > maxLines
  const collapsed = longish && !active && !expanded
  return (
    <>
      <div
        className="relative overflow-hidden"
        style={collapsed ? { maxHeight: `${collapsedEm}em` } : undefined}
      >
        <Markdown text={text} />
        {collapsed && (
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t from-card to-transparent" />
        )}
      </div>
      {longish && !active && (
        <button
          className="mt-1 rounded text-xs font-medium text-primary outline-none transition-colors hover:text-primary/80 focus-visible:ring-2 focus-visible:ring-ring"
          onClick={() => setExpanded((e) => !e)}
        >
          {expanded ? 'Show less' : 'Show more'}
        </button>
      )}
    </>
  )
}
