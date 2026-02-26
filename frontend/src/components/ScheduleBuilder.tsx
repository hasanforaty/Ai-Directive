import { useState } from 'react'
import { Input } from '@/components/ui/input'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'

// A friendly schedule picker that emits a cron string — so users never have to
// know cron syntax. Mount with key={workflowId} so it resets per workflow.

const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

type Parts = { freq: string; minute: number; hour: number; dom: number; dow: number; raw: string }

function parseCron(cron: string): Parts {
  const base: Parts = { freq: 'manual', minute: 0, hour: 8, dom: 1, dow: 1, raw: cron || '' }
  if (!cron || !cron.trim()) return base
  const f = cron.trim().split(/\s+/)
  if (f.length !== 5) return { ...base, freq: 'custom' }
  const [m, h, dom, mon, dow] = f
  const n = (x: string, d: number) => (/^\d+$/.test(x) ? parseInt(x, 10) : d)
  if (mon === '*' && dom === '*' && dow === '*' && h === '*') return { ...base, freq: 'hourly', minute: n(m, 0) }
  if (mon === '*' && dom === '*' && dow === '*') return { ...base, freq: 'daily', minute: n(m, 0), hour: n(h, 8) }
  if (mon === '*' && dom === '*' && dow !== '*') return { ...base, freq: 'weekly', minute: n(m, 0), hour: n(h, 8), dow: n(dow, 1) }
  if (mon === '*' && dom !== '*' && dow === '*') return { ...base, freq: 'monthly', minute: n(m, 0), hour: n(h, 8), dom: n(dom, 1) }
  return { ...base, freq: 'custom' }
}

function buildCron(p: Parts): string {
  switch (p.freq) {
    case 'manual': return ''
    case 'hourly': return `${p.minute} * * * *`
    case 'daily': return `${p.minute} ${p.hour} * * *`
    case 'weekly': return `${p.minute} ${p.hour} * * ${p.dow}`
    case 'monthly': return `${p.minute} ${p.hour} ${p.dom} * *`
    case 'custom': return p.raw
    default: return ''
  }
}

function describe(p: Parts): string {
  const t = `${String(p.hour).padStart(2, '0')}:${String(p.minute).padStart(2, '0')}`
  switch (p.freq) {
    case 'manual': return 'Manual only — runs when you click Run now'
    case 'hourly': return `Every hour at :${String(p.minute).padStart(2, '0')}`
    case 'daily': return `Every day at ${t}`
    case 'weekly': return `Every ${DAYS[p.dow]} at ${t}`
    case 'monthly': return `Day ${p.dom} of each month at ${t}`
    case 'custom': return p.raw ? `Custom: ${p.raw}` : 'Custom cron'
    default: return ''
  }
}

export function describeCron(cron: string): string {
  return describe(parseCron(cron || ''))
}

export function ScheduleBuilder({ value, onChange }: { value: string; onChange: (cron: string) => void }) {
  const [p, setP] = useState<Parts>(() => parseCron(value))
  const update = (patch: Partial<Parts>) => {
    const np = { ...p, ...patch }
    setP(np)
    onChange(buildCron(np))
  }
  const time = `${String(p.hour).padStart(2, '0')}:${String(p.minute).padStart(2, '0')}`
  const setTime = (v: string) => {
    const [h, m] = v.split(':').map(Number)
    update({ hour: h || 0, minute: m || 0 })
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select
        value={p.freq}
        onValueChange={(freq) => update({ freq, ...(freq === 'custom' && !p.raw ? { raw: value || '0 8 * * *' } : {}) })}
      >
        <SelectTrigger className="w-[150px]"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value="manual">Manual only</SelectItem>
          <SelectItem value="hourly">Hourly</SelectItem>
          <SelectItem value="daily">Daily</SelectItem>
          <SelectItem value="weekly">Weekly</SelectItem>
          <SelectItem value="monthly">Monthly</SelectItem>
          <SelectItem value="custom">Custom cron</SelectItem>
        </SelectContent>
      </Select>

      {p.freq === 'hourly' && (
        <label className="flex items-center gap-2 text-sm text-muted-foreground">at minute
          <Input type="number" min={0} max={59} value={p.minute} onChange={(e) => update({ minute: +e.target.value })} className="h-9 w-20" />
        </label>
      )}
      {(p.freq === 'daily' || p.freq === 'weekly' || p.freq === 'monthly') && (
        <Input type="time" value={time} onChange={(e) => setTime(e.target.value)} className="h-9 w-[130px]" />
      )}
      {p.freq === 'weekly' && (
        <Select value={String(p.dow)} onValueChange={(v) => update({ dow: +v })}>
          <SelectTrigger className="w-[140px]"><SelectValue /></SelectTrigger>
          <SelectContent>{DAYS.map((d, k) => <SelectItem key={k} value={String(k)}>{d}</SelectItem>)}</SelectContent>
        </Select>
      )}
      {p.freq === 'monthly' && (
        <label className="flex items-center gap-2 text-sm text-muted-foreground">day
          <Input type="number" min={1} max={31} value={p.dom} onChange={(e) => update({ dom: +e.target.value })} className="h-9 w-20" />
        </label>
      )}
      {p.freq === 'custom' && (
        <Input placeholder="m h dom mon dow" value={p.raw} onChange={(e) => update({ raw: e.target.value })} className="h-9 w-[180px] font-mono" />
      )}

      <span className="text-sm text-muted-foreground">{describe(p)}</span>
    </div>
  )
}
