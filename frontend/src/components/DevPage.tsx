import { useEffect, useMemo, useState } from 'react'
import { Activity, AlertTriangle, CheckCircle2, ChevronDown, ExternalLink, FlaskConical, Loader2, RefreshCw, Server, Wrench } from 'lucide-react'
import { api } from '../api'
import type { DevStatus, McpToolCall, Model, ProviderSmokeResult } from '../types'
import { cn } from '@/lib/utils'
import { providerLabel } from '@/lib/modelDisplay'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ModelSelector } from './ModelSelector'

function tone(ok: boolean) {
  return ok
    ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300'
    : 'border-red-900/60 bg-red-500/10 text-red-300'
}

function checkTone(level: string) {
  if (level === 'ok') return 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300'
  if (level === 'error') return 'border-red-900/60 bg-red-500/10 text-red-300'
  if (level === 'disabled') return 'border-border bg-secondary text-muted-foreground'
  return 'border-amber-900/60 bg-amber-500/10 text-amber-300'
}

function SmokeRow({ result }: { result: ProviderSmokeResult }) {
  return (
    <div className="rounded-lg border border-border bg-secondary/20 p-3">
      <div className="flex flex-wrap items-center gap-2">
        {result.ok ? <CheckCircle2 className="size-4 text-emerald-400" /> : <AlertTriangle className="size-4 text-red-400" />}
        <span className="min-w-0 flex-1 truncate font-mono text-xs">{result.model_id}</span>
        <Badge variant="outline" className={tone(result.ok)}>{result.category}</Badge>
        <span className="text-xs text-muted-foreground">{result.duration_ms} ms</span>
      </div>
      <p className="mt-2 line-clamp-3 text-xs text-muted-foreground">{result.message}</p>
    </div>
  )
}

function formatTime(ts: number) {
  if (!ts) return 'unknown time'
  return new Date(ts * 1000).toLocaleString()
}

function summaryPreview(value: string | null) {
  if (!value) return 'none'
  return value.length > 260 ? `${value.slice(0, 260)}…` : value
}

function McpToolCallRow({ call }: { call: McpToolCall }) {
  const [expanded, setExpanded] = useState(false)
  const ok = call.status === 'ok'
  const input = call.input_summary || 'none'
  const output = call.error || call.output_summary || 'none'
  return (
    <div className="rounded-lg border border-border bg-secondary/20 p-3">
      <div className="flex flex-wrap items-center gap-2">
        {ok ? <CheckCircle2 className="size-4 text-emerald-400" /> : <AlertTriangle className="size-4 text-red-400" />}
        <span className="min-w-0 flex-1 truncate font-mono text-xs">
          {call.server}/{call.tool}
        </span>
        <Badge variant="outline" className={tone(ok)}>{call.status}</Badge>
        <Badge variant="secondary">{call.mutates ? 'mutating' : 'read-only'}</Badge>
        <Button size="icon" variant="ghost" className="h-7 w-7" onClick={() => setExpanded((v) => !v)} aria-label={expanded ? 'Collapse tool call' : 'Expand tool call'}>
          <ChevronDown className={cn('size-4 transition-transform', expanded && 'rotate-180')} />
        </Button>
      </div>
      <div className="mt-2 text-[11px] text-muted-foreground">{formatTime(call.created_at)}</div>
      <div className="mt-2 grid gap-2 md:grid-cols-2">
        <div>
          <div className="mb-1 text-[11px] font-medium uppercase text-muted-foreground">Input</div>
          <code className={cn('block whitespace-pre-wrap break-words rounded bg-background px-2 py-1 text-[11px] text-muted-foreground', expanded ? 'max-h-72 overflow-auto' : 'max-h-24 overflow-hidden')}>
            {expanded ? input : summaryPreview(input)}
          </code>
        </div>
        <div>
          <div className="mb-1 text-[11px] font-medium uppercase text-muted-foreground">
            {call.error ? 'Error' : 'Output'}
          </div>
          <code className={cn('block whitespace-pre-wrap break-words rounded bg-background px-2 py-1 text-[11px] text-muted-foreground', expanded ? 'max-h-72 overflow-auto' : 'max-h-24 overflow-hidden')}>
            {expanded ? output : summaryPreview(output)}
          </code>
        </div>
      </div>
    </div>
  )
}

export function DevPage() {
  const [status, setStatus] = useState<DevStatus | null>(null)
  const [models, setModels] = useState<Model[]>([])
  const [selected, setSelected] = useState('')
  const [allowPaid, setAllowPaid] = useState(false)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const chatModels = useMemo(() => models.filter((m) => m.available && m.chat), [models])
  const selectedModel = chatModels.find((m) => m.id === selected)

  async function load() {
    setError(null)
    try {
      const [nextStatus, nextModels] = await Promise.all([api.devStatus(), api.models()])
      setStatus(nextStatus)
      setModels(nextModels)
      const first = nextModels.find((m) => m.available && m.chat)
      setSelected((cur) => cur || first?.id || '')
    } catch (e) {
      setError((e as Error).message)
    }
  }

  useEffect(() => { void load() }, [])

  async function runSmoke() {
    if (!selected) return
    setRunning(true); setError(null)
    try {
      const result = await api.providerSmoke(selected, allowPaid)
      setStatus((prev) => prev ? { ...prev, smoke_results: [result, ...prev.smoke_results.filter((r) => r.checked_at !== result.checked_at)].slice(0, 20) } : prev)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setRunning(false)
    }
  }

  return (
    <main className="flex h-full min-w-0 flex-1 flex-col overflow-y-auto p-6 max-lg:p-4">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Dev status</h1>
          <p className="mt-1 text-sm text-muted-foreground">Server readiness, test commands, and opt-in live provider smoke checks.</p>
        </div>
        <Button variant="outline" className="gap-1.5" onClick={() => void load()}>
          <RefreshCw className="size-4" /> Refresh
        </Button>
      </div>

      {error && (
        <div className="mb-4 rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">
          {error}
        </div>
      )}

      <section className="mb-4 rounded-xl border border-border bg-card p-4">
        <div className="mb-3 flex items-center gap-2">
          <Activity className="size-4 text-primary" />
          <h2 className="text-sm font-semibold">Service health</h2>
        </div>
        <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
          {(status?.services ?? []).map((service) => (
            <div key={service.id} className="rounded-lg border border-border bg-secondary/20 p-3">
              <div className="mb-1.5 flex flex-wrap items-center gap-2">
                <Badge variant="outline" className={checkTone(service.level)}>{service.status}</Badge>
                <span className="min-w-0 flex-1 truncate text-sm font-medium">{service.name}</span>
                {service.url && (
                  <a href={service.url} target="_blank" rel="noreferrer" className="text-muted-foreground hover:text-foreground" title={service.url}>
                    <ExternalLink className="size-3.5" />
                  </a>
                )}
              </div>
              <p className="line-clamp-3 text-xs text-muted-foreground">{service.detail}</p>
              {service.page && <p className="mt-1 text-[11px] text-muted-foreground">{service.page}</p>}
            </div>
          ))}
          {status && status.services.length === 0 && (
            <p className="text-sm text-muted-foreground">No service checks returned.</p>
          )}
        </div>
      </section>

      <div className="grid gap-3 lg:grid-cols-3">
        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-3 flex items-center gap-2">
            <Server className="size-4 text-primary" />
            <h2 className="text-sm font-semibold">Server</h2>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant="outline" className={tone(Boolean(status?.health.ok))}>backend {status?.health.ok ? 'ok' : 'unknown'}</Badge>
            <Badge variant="outline" className={tone(Boolean(status?.health.ollama_reachable))}>ollama {status?.health.ollama_reachable ? 'reachable' : 'offline'}</Badge>
          </div>
        </section>

        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-3 flex items-center gap-2">
            <Activity className="size-4 text-primary" />
            <h2 className="text-sm font-semibold">Models</h2>
          </div>
          <div className="text-2xl font-semibold">{status?.models.available_chat ?? 0}</div>
          <p className="text-xs text-muted-foreground">available chat routes from {status?.models.total ?? 0} total rows</p>
          <div className="mt-3 flex flex-wrap gap-1.5">
            {Object.entries(status?.models.by_provider ?? {}).map(([provider, count]) => (
              <Badge key={provider} variant="secondary">{providerLabel(provider)} · {count}</Badge>
            ))}
          </div>
        </section>

        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-3 flex items-center gap-2">
            <FlaskConical className="size-4 text-primary" />
            <h2 className="text-sm font-semibold">Provider smoke</h2>
          </div>
          <div className="space-y-2">
            <ModelSelector value={selected} onChange={setSelected} models={chatModels} placeholder="Select model" />
            <label className="flex items-start gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                className="mt-0.5 accent-[var(--primary)]"
                checked={allowPaid}
                onChange={(e) => setAllowPaid(e.target.checked)}
              />
              <span>Allow paid smoke call for the selected route.</span>
            </label>
            <Button className="w-full gap-1.5" disabled={!selected || running || (selectedModel?.paid && !allowPaid)} onClick={() => void runSmoke()}>
              {running ? <Loader2 className="size-4 animate-spin" /> : <FlaskConical className="size-4" />}
              Run smoke
            </Button>
          </div>
        </section>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1.2fr_0.8fr]">
        <section className="rounded-xl border border-border bg-card p-4">
          <h2 className="mb-3 text-sm font-semibold">Diagnostics</h2>
          <div className="space-y-2">
            {(status?.diagnostics.checks ?? []).map((check) => (
              <div key={check.id} className="rounded-lg border border-border bg-secondary/20 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className={checkTone(check.level)}>{check.level}</Badge>
                  <span className="font-medium">{check.title}</span>
                </div>
                <p className="mt-1 text-sm text-muted-foreground">{check.detail}</p>
                {check.fix && <p className="mt-1 text-xs text-muted-foreground">{check.fix}</p>}
              </div>
            ))}
          </div>
        </section>

        <section className="rounded-xl border border-border bg-card p-4">
          <h2 className="mb-3 text-sm font-semibold">Test commands</h2>
          <div className="space-y-2">
            {(status?.test_commands ?? []).map((cmd) => (
              <div key={cmd.id} className="rounded-lg border border-border bg-secondary/20 p-3">
                <div className="text-sm font-medium">{cmd.label}</div>
                <code className="mt-1 block break-all rounded bg-background px-2 py-1 text-xs text-muted-foreground">{cmd.command}</code>
              </div>
            ))}
          </div>
        </section>
      </div>

      <section className="mt-4 rounded-xl border border-border bg-card p-4">
        <div className="mb-3 flex items-center gap-2">
          <Wrench className="size-4 text-primary" />
          <h2 className="text-sm font-semibold">Recent MCP tool calls</h2>
        </div>
        <div className={cn('grid gap-2', (status?.mcp_tool_calls.length ?? 0) > 1 && 'xl:grid-cols-2')}>
          {(status?.mcp_tool_calls ?? []).length
            ? status!.mcp_tool_calls.map((call) => <McpToolCallRow key={call.id} call={call} />)
            : <p className="text-sm text-muted-foreground">No MCP tool calls recorded yet.</p>}
        </div>
      </section>

      <section className="mt-4 rounded-xl border border-border bg-card p-4">
        <h2 className="mb-3 text-sm font-semibold">Recent smoke results</h2>
        <div className={cn('grid gap-2', (status?.smoke_results.length ?? 0) > 1 && 'md:grid-cols-2')}>
          {(status?.smoke_results ?? []).length
            ? status!.smoke_results.map((result) => <SmokeRow key={`${result.model_id}-${result.checked_at}`} result={result} />)
            : <p className="text-sm text-muted-foreground">No smoke checks run in this backend process.</p>}
        </div>
      </section>
    </main>
  )
}
