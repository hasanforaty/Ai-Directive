import { useState } from 'react'
import type { CouncilState, SourceState } from '../types'
import { Markdown } from './Markdown'

const dot: Record<string, string> = { streaming: '◍', done: '●', error: '⚠' }

// A member's answer can be long (especially code). Show a short window by
// default and let the user expand the ones they care about.
function MemberPanel({ id, m }: { id: string; m: SourceState }) {
  const [expanded, setExpanded] = useState(false)
  const longish = m.text.length > 240 || m.text.split('\n').length > 8
  return (
    <div className={`council-member ${m.status}`}>
      <div className="cm-head">
        <span className="cm-dot">{dot[m.status]}</span> {id}
      </div>
      <div className={`cm-body ${longish && !expanded ? 'collapsed' : ''}`}>
        {m.text ? <Markdown text={m.text} /> : <span className="muted">…</span>}
      </div>
      {longish && (
        <button className="cm-toggle" onClick={() => setExpanded((e) => !e)}>
          {expanded ? 'Show less' : 'Show more'}
        </button>
      )}
    </div>
  )
}

export function CouncilMessage({ council }: { council: CouncilState }) {
  // Live turns show the panel; a turn loaded from history collapses it so the
  // chat reads cleanly, with a toggle to inspect the member answers.
  const [showPanel, setShowPanel] = useState(!council.persisted)
  const n = council.memberOrder.length

  return (
    <div className="council">
      <button className="panel-toggle" onClick={() => setShowPanel((s) => !s)}>
        {showPanel ? `▾ Hide ${n} model answers` : `▸ Show ${n} model answers`}
      </button>

      {showPanel && (
        <div className="council-panel">
          {council.memberOrder.map((id) => (
            <MemberPanel key={id} id={id} m={council.members[id]} />
          ))}
        </div>
      )}

      <div className={`council-judge phase-${council.phase}`}>
        <div className="cj-head">
          <span className="cm-dot">{dot[council.judge.status]}</span> judge · {council.judgeId}
          {council.phase === 'members' && <span className="cj-wait"> (waiting for panel…)</span>}
        </div>
        <div className="cj-body">
          {council.judge.text
            ? <Markdown text={council.judge.text} />
            : (council.phase !== 'members' ? <span className="muted">…</span> : null)}
        </div>
      </div>
    </div>
  )
}
