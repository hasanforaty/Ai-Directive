import { useState } from 'react'
import {
  AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, Columns2, Loader2, Rows3,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import type { CouncilState, SourceState } from '../types'
import { Collapsible } from './Collapsible'

function StatusIcon({ status }: { status: SourceState['status'] }) {
  if (status === 'done') return <CheckCircle2 className="size-3.5 text-emerald-400" />
  if (status === 'error') return <AlertTriangle className="size-3.5 text-red-400" />
  return <Loader2 className="size-3.5 animate-spin text-primary" />
}

// A member's answer can be long (especially code). Show a short window by
// default (tighter than the judge, since members are secondary).
function MemberPanel({ id, m, compact = false }: { id: string; m: SourceState; compact?: boolean }) {
  return (
    <div className={cn('rounded-lg border bg-card p-3', m.status === 'error' ? 'border-red-900/60' : 'border-border')}>
      <div className="mb-1.5 flex items-center gap-1.5 text-xs text-muted-foreground">
        <StatusIcon status={m.status} /> {id}
        {m.role && (
          <span className="rounded-full border border-primary/40 bg-primary/10 px-1.5 py-0 text-[10px] text-primary">
            {m.role}
          </span>
        )}
      </div>
      <div className="text-sm leading-relaxed">
        {m.text
          ? <Collapsible text={m.text} active={m.status === 'streaming'} maxChars={compact ? 240 : 420} maxLines={compact ? 8 : 12} collapsedEm={compact ? 8 : 12} />
          : <span className="text-muted-foreground">…</span>}
      </div>
    </div>
  )
}

export function CouncilMessage({ council }: { council: CouncilState }) {
  const [selected, setSelected] = useState(0)
  const [compare, setCompare] = useState(false)
  const n = council.memberOrder.length
  const selectedIndex = Math.min(selected, Math.max(0, n - 1))
  const selectedId = council.memberOrder[selectedIndex]
  const waitingLabel = council.phase === 'critique' ? ' (critiquing panel...)' : council.phase === 'members' ? ' (waiting for panel...)' : ''

  function move(delta: number) {
    if (!n) return
    setSelected((i) => (i + delta + n) % n)
  }

  return (
    <div className="w-full space-y-3">
      <div className={cn('rounded-lg border border-primary/40 bg-secondary p-3.5', council.phase === 'members' && 'opacity-70')}>
        <div className="mb-1.5 flex items-center gap-1.5 text-sm font-medium">
          <StatusIcon status={council.judge.status} /> judge · {council.judgeId}
          {waitingLabel && <span className="font-normal text-muted-foreground">{waitingLabel}</span>}
        </div>
        <div className="leading-relaxed">
          {council.judge.text
            ? <Collapsible text={council.judge.text} active={council.judge.status === 'streaming'} />
            : (council.phase !== 'members' ? <span className="text-muted-foreground">…</span> : null)}
        </div>
      </div>

      <div className="rounded-lg border border-border bg-card p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-medium">Panel answers</div>
            <div className="text-xs text-muted-foreground">{n} model{n === 1 ? '' : 's'} responded before the judge</div>
          </div>
          <div className="flex items-center gap-1.5">
            <Button
              variant={compare ? 'secondary' : 'default'}
              size="sm"
              className="gap-1.5"
              onClick={() => setCompare(false)}
            >
              <Rows3 className="size-3.5" />
              Branch
            </Button>
            <Button
              variant={compare ? 'default' : 'secondary'}
              size="sm"
              className="gap-1.5"
              onClick={() => setCompare(true)}
            >
              <Columns2 className="size-3.5" />
              Compare
            </Button>
          </div>
        </div>

        {compare ? (
          <div className="grid gap-2.5 [grid-template-columns:repeat(auto-fit,minmax(220px,1fr))]">
            {council.memberOrder.map((id) => (
              <MemberPanel key={id} id={id} m={council.members[id]} compact />
            ))}
          </div>
        ) : selectedId ? (
          <>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Button variant="secondary" size="icon-sm" onClick={() => move(-1)} disabled={n <= 1} title="Previous answer">
                <ChevronLeft className="size-4" />
              </Button>
              <div className="min-w-0 flex-1 text-xs text-muted-foreground">
                {selectedIndex + 1} of {n} · <span className="text-foreground">{selectedId}</span>
              </div>
              <Button variant="secondary" size="icon-sm" onClick={() => move(1)} disabled={n <= 1} title="Next answer">
                <ChevronRight className="size-4" />
              </Button>
            </div>
            <MemberPanel id={selectedId} m={council.members[selectedId]} />
            {n > 1 && (
              <div className="mt-2 flex flex-wrap gap-1">
                {council.memberOrder.map((id, i) => (
                  <button
                    key={id}
                    onClick={() => setSelected(i)}
                    aria-pressed={i === selectedIndex}
                    className={cn(
                      'rounded-full border px-2 py-0.5 text-[11px] outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring',
                      i === selectedIndex
                        ? 'border-primary bg-primary/15 text-foreground'
                        : 'border-border bg-secondary text-muted-foreground hover:text-foreground',
                    )}
                  >
                    {i + 1}
                  </button>
                ))}
              </div>
            )}
          </>
        ) : (
          <span className="text-sm text-muted-foreground">Waiting for panel answers…</span>
        )}
      </div>
    </div>
  )
}
