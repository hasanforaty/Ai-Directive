import type { CouncilState } from '../types'
import { Markdown } from './Markdown'

const dot: Record<string, string> = { streaming: '◍', done: '●', error: '⚠' }

export function CouncilMessage({ council }: { council: CouncilState }) {
  return (
    <div className="council">
      <div className="council-panel">
        {council.memberOrder.map((id) => {
          const m = council.members[id]
          return (
            <div key={id} className={`council-member ${m.status}`}>
              <div className="cm-head">
                <span className="cm-dot">{dot[m.status]}</span> {id}
              </div>
              <div className="cm-body">{m.text ? <Markdown text={m.text} /> : <span className="muted">…</span>}</div>
            </div>
          )
        })}
      </div>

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
