import { useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Loader2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { CouncilState, SourceState } from '../types'
import { Collapsible } from './Collapsible'

function StatusIcon({ status }: { status: SourceState['status'] }) {
  if (status === 'done') return <CheckCircle2 className="size-3.5 text-emerald-400" />
  if (status === 'error') return <AlertTriangle className="size-3.5 text-red-400" />
  return <Loader2 className="size-3.5 animate-spin text-primary" />
}

// A member's answer can be long (especially code). Show a short window by
// default (tighter than the judge, since members are secondary).
function MemberPanel({ id, m }: { id: string; m: SourceState }) {
  return (
    <div className={cn('rounded-lg border bg-card p-3', m.status === 'error' ? 'border-red-900/60' : 'border-border')}>
      <div className="mb-1.5 flex items-center gap-1.5 text-xs text-muted-foreground">
        <StatusIcon status={m.status} /> {id}
      </div>
      <div className="text-sm leading-relaxed">
        {m.text
          ? <Collapsible text={m.text} active={m.status === 'streaming'} maxChars={240} maxLines={8} collapsedEm={8} />
          : <span className="text-muted-foreground">…</span>}
      </div>
    </div>
  )
}

export function CouncilMessage({ council }: { council: CouncilState }) {
  // Live turns show the panel; a turn loaded from history collapses it so the
  // chat reads cleanly, with a toggle to inspect the member answers.
  const [showPanel, setShowPanel] = useState(!council.persisted)
  const n = council.memberOrder.length

  return (
    <div className="w-full">
      <button
        onClick={() => setShowPanel((s) => !s)}
        className="mb-2 inline-flex items-center gap-1 rounded text-xs font-medium text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      >
        {showPanel ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
        {showPanel ? `Hide ${n} model answers` : `Show ${n} model answers`}
      </button>

      {showPanel && (
        <div className="mb-3 grid gap-2.5 [grid-template-columns:repeat(auto-fit,minmax(220px,1fr))]">
          {council.memberOrder.map((id) => (
            <MemberPanel key={id} id={id} m={council.members[id]} />
          ))}
        </div>
      )}

      <div className={cn('rounded-lg border border-primary/40 bg-secondary p-3.5', council.phase === 'members' && 'opacity-70')}>
        <div className="mb-1.5 flex items-center gap-1.5 text-sm font-medium">
          <StatusIcon status={council.judge.status} /> judge · {council.judgeId}
          {council.phase === 'members' && <span className="font-normal text-muted-foreground"> (waiting for panel…)</span>}
        </div>
        <div className="leading-relaxed">
          {council.judge.text
            ? <Collapsible text={council.judge.text} active={council.judge.status === 'streaming'} />
            : (council.phase !== 'members' ? <span className="text-muted-foreground">…</span> : null)}
        </div>
      </div>
    </div>
  )
}
