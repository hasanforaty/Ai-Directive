import { useEffect, useState } from 'react'
import { ChevronDown, ChevronRight, Cpu, Loader2, MemoryStick, Zap } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import type { LoadedModel } from '../types'

const KEEP_ALIVE = [
  { label: '5 min', value: '5m' },
  { label: '30 min', value: '30m' },
  { label: 'Until I unload', value: '-1' },
]

function expiresIn(iso: string | null): string | null {
  if (!iso) return null
  const ms = new Date(iso).getTime() - Date.now()
  if (ms <= 0) return null
  const m = Math.round(ms / 60000)
  return m >= 60 ? `${Math.round(m / 60)}h` : `${m}m`
}

function PlacementBadge({ placement }: { placement: LoadedModel['placement'] }) {
  const cls = placement === 'gpu'
    ? 'bg-emerald-500/15 text-emerald-400'
    : placement === 'partial' ? 'bg-amber-500/15 text-amber-400' : 'bg-secondary text-muted-foreground'
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium', cls)}>
      <Cpu className="size-3" />{placement.toUpperCase()}
    </span>
  )
}

interface Props {
  installed: { name: string; label: string }[]
  hostRamGb: number
  onChanged: () => void
}

// "Loaded in memory" — visibility + manual warm/unload over Ollama's /api/ps.
// Warming removes load time (cold-load), not weight: an over-budget model still
// offloads/swaps and stays slow. Ollama also auto-unloads after its idle timer;
// this is a manual override, not a replacement for it.
export function MemoryPanel({ installed, hostRamGb, onChanged }: Props) {
  const [loaded, setLoaded] = useState<LoadedModel[]>([])
  const [warmName, setWarmName] = useState('')
  const [keepAlive, setKeepAlive] = useState('30m')
  const [busy, setBusy] = useState<string | null>(null) // resident name being unloaded, or 'warm'
  const [expanded, setExpanded] = useState(false)       // compact summary by default

  async function refresh() {
    try { setLoaded(await api.loadedModels()) } catch { /* daemon down — keep last */ }
  }
  // Poll while the panel is mounted (the Models page is visible), but skip
  // ticks while the tab is hidden and catch up when it becomes visible again.
  useEffect(() => {
    void refresh()
    const id = window.setInterval(() => {
      if (!document.hidden) void refresh()
    }, 4000)
    const onVisible = () => { if (!document.hidden) void refresh() }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      clearInterval(id)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [])

  const totalGb = loaded.reduce((s, m) => s + m.size_gb, 0)
  const pct = hostRamGb > 0 ? Math.min(100, Math.round((totalGb / hostRamGb) * 100)) : 0

  async function warm() {
    if (!warmName) return
    setBusy('warm')
    try {
      await api.warmModel(warmName, keepAlive)
      toast.success(`Warmed ${warmName}`, { description: 'Loaded into memory — the next call skips cold-load.' })
      await refresh(); onChanged()
    } catch (e) {
      toast.error('Could not warm model', { description: (e as Error).message })
    } finally { setBusy(null) }
  }

  async function unload(name: string) {
    setBusy(name)
    try {
      await api.unloadModel(name)
      toast.success(`Unloaded ${name}`)
      await refresh(); onChanged()
    } catch (e) {
      toast.error('Could not unload model', { description: (e as Error).message })
    } finally { setBusy(null) }
  }

  return (
    <div className="mb-5 rounded-xl border border-border bg-card">
      {/* Compact, always-visible summary — glanceable memory status. */}
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="grid w-full grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2 px-4 py-2.5 text-left sm:flex sm:gap-3"
      >
        <MemoryStick className="row-span-2 size-4 shrink-0 text-primary sm:row-span-1" />
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 sm:contents">
          <span className="min-w-0 truncate text-sm font-medium">Loaded in memory</span>
          <span className="min-w-0 truncate text-xs text-muted-foreground">
            {loaded.length === 0 ? 'none' : `${loaded.length} model${loaded.length === 1 ? '' : 's'} · ${totalGb.toFixed(1)}/${hostRamGb}GB`}
          </span>
        </div>
        <div className="col-span-2 col-start-2 h-1.5 min-w-0 overflow-hidden rounded-full bg-secondary sm:mx-1 sm:min-w-[48px] sm:flex-1" title={`${pct}% of RAM held by loaded models`}>
          <div
            className={cn('h-full rounded-full transition-all', pct > 85 ? 'bg-red-400' : pct > 60 ? 'bg-amber-400' : 'bg-primary')}
            style={{ width: `${pct}%` }}
          />
        </div>
        {expanded ? <ChevronDown className="size-4 shrink-0 text-muted-foreground" /> : <ChevronRight className="size-4 shrink-0 text-muted-foreground" />}
      </button>

      {expanded && (
      <div className="border-t border-border p-4 pt-3">
      {loaded.length === 0 ? (
        <p className="text-sm text-muted-foreground">No models loaded.</p>
      ) : (
        <div className="space-y-1.5">
          {loaded.map((m) => {
            const exp = expiresIn(m.expires_at)
            return (
              <div key={m.name} className="flex items-center justify-between gap-3 rounded-lg bg-secondary/50 px-3 py-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="truncate text-sm font-medium">{m.name}</span>
                  <PlacementBadge placement={m.placement} />
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {m.size_gb}GB{exp ? ` · ${exp} left` : ''}
                  </span>
                </div>
                <Button size="sm" variant="secondary" className="shrink-0" disabled={busy === m.name} onClick={() => unload(m.name)}>
                  {busy === m.name ? <Loader2 className="size-3.5 animate-spin" /> : 'Unload'}
                </Button>
              </div>
            )
          })}
        </div>
      )}

      <div className="mt-3 grid grid-cols-1 gap-2 border-t border-border pt-3 sm:flex sm:flex-wrap sm:items-center">
        <span className="text-xs text-muted-foreground sm:shrink-0">Warm a model:</span>
        <Select value={warmName || ''} onValueChange={setWarmName}>
          <SelectTrigger className="h-8 w-full sm:w-[220px]"><SelectValue placeholder="Pick a model" /></SelectTrigger>
          <SelectContent>
            {installed.length === 0 && <div className="px-2 py-1.5 text-sm text-muted-foreground">No installed models</div>}
            {installed.map((m) => <SelectItem key={m.name} value={m.name}>{m.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={keepAlive} onValueChange={setKeepAlive}>
          <SelectTrigger className="h-8 w-full sm:w-[150px]"><SelectValue /></SelectTrigger>
          <SelectContent>
            {KEEP_ALIVE.map((k) => <SelectItem key={k.value} value={k.value}>{k.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <Button size="sm" className="w-full gap-1.5 sm:w-auto" disabled={!warmName || busy === 'warm'} onClick={warm}>
          {busy === 'warm' ? <Loader2 className="size-3.5 animate-spin" /> : <Zap className="size-3.5" />}
          Warm
        </Button>
      </div>
      <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground">
        Warming removes load time, not model weight — an over-budget model still offloads/swaps and stays slow.
        Ollama auto-unloads after an idle timer; “Until I unload” holds it resident.
      </p>
      </div>
      )}
    </div>
  )
}
