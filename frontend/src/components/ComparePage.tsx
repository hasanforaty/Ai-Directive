import { useEffect, useMemo, useState } from 'react'
import { BookOpen, Brain, Columns2, Download, Globe, Loader2, Play, X } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { GroundingSource, Model, StreamEvent, UsageTelemetry } from '../types'
import { routeDetail, routeLabel } from '@/lib/modelDisplay'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { ModelMultiList, shortModelId } from './ModelSelector'

type CompareStatus = 'idle' | 'running' | 'done' | 'error'

interface CompareResult {
  modelId: string
  content: string
  status: CompareStatus
  error?: string
  sources?: GroundingSource[]
  usage?: UsageTelemetry
}

function parseUrls(value: string): string[] {
  const seen = new Set<string>()
  return value.split(/[\n,]/).map((url) => url.trim()).filter((url) => {
    if (!url || seen.has(url)) return false
    seen.add(url)
    return true
  })
}

function sourceLabel(source: GroundingSource) {
  if (source.kind === 'error') return source.title
  return `${source.n ? `[${source.n}] ` : ''}${source.title}`
}

function SourcesStrip({ sources }: { sources?: GroundingSource[] }) {
  if (!sources?.length) return null
  return (
    <div className="mt-3 flex flex-wrap gap-1.5">
      {sources.map((source, index) => {
        const Icon = source.kind === 'web' ? Globe : source.kind === 'memory' ? Brain : BookOpen
        const className = source.kind === 'error'
          ? 'border-amber-900/60 bg-amber-500/10 text-amber-300'
          : 'border-border bg-secondary/60 text-muted-foreground hover:text-foreground'
        const chip = (
          <span
            className={cn('inline-flex max-w-[220px] items-center gap-1 rounded-md border px-2 py-0.5 text-[11px]', className)}
            title={source.kind === 'web' ? source.url : source.text || source.source || ''}
          >
            <Icon className="size-3 shrink-0" />
            <span className="truncate">{sourceLabel(source)}</span>
          </span>
        )
        return source.kind === 'web' && source.url
          ? <a key={index} href={source.url} target="_blank" rel="noreferrer">{chip}</a>
          : <span key={index}>{chip}</span>
      })}
    </div>
  )
}

function UsageStrip({ usage }: { usage?: UsageTelemetry }) {
  if (!usage) return null
  const total = usage.total_tokens ?? usage.total_tokens_est
  const input = usage.input_tokens ?? usage.input_tokens_est
  const output = usage.output_tokens ?? usage.output_tokens_est
  const exact = usage.estimated === false && usage.total_tokens != null
  const duration = usage.duration_ms >= 1000 ? `${(usage.duration_ms / 1000).toFixed(1)}s` : `${usage.duration_ms}ms`
  return (
    <div className="mt-3 flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{exact ? '' : '~'}{total} tokens</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">in {input} · out {output}</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{usage.usage_source ?? (exact ? 'provider' : 'estimate')}</span>
      <span className="rounded-md border border-border bg-secondary/50 px-2 py-0.5">{duration}</span>
    </div>
  )
}

function exportMarkdown(prompt: string, results: CompareResult[], models: Model[]) {
  const byId = new Map(models.map((model) => [model.id, model]))
  const lines = [
    '# Model comparison',
    '',
    '## Prompt',
    '',
    prompt,
    '',
    '## Results',
    '',
  ]
  for (const result of results) {
    const model = byId.get(result.modelId)
    lines.push(`### ${model?.label ?? result.modelId}`)
    lines.push('')
    lines.push(`Route: ${model ? routeDetail(model) : result.modelId}`)
    if (result.usage) {
      const total = result.usage.total_tokens ?? result.usage.total_tokens_est
      lines.push(`Usage: ${total} tokens, ${result.usage.duration_ms} ms`)
    }
    if (result.sources?.length) {
      lines.push(`Sources: ${result.sources.map(sourceLabel).join(', ')}`)
    }
    lines.push('')
    lines.push(result.error ? `Error: ${result.error}` : (result.content || '_No answer._'))
    lines.push('')
  }
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `model-comparison-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.md`
  a.click()
  URL.revokeObjectURL(url)
}

export function ComparePage({ models }: { models: Model[] }) {
  const available = useMemo(() => models.filter((model) => model.chat && model.available), [models])
  const [selected, setSelected] = useState<string[]>([])
  const [prompt, setPrompt] = useState('')
  const [useDocs, setUseDocs] = useState(false)
  const [useWeb, setUseWeb] = useState(false)
  const [useMemory, setUseMemory] = useState(false)
  const [fetchUrlText, setFetchUrlText] = useState('')
  const [ragTags, setRagTags] = useState<string[]>([])
  const [selectedTags, setSelectedTags] = useState<string[]>([])
  const [running, setRunning] = useState(false)
  const [results, setResults] = useState<Record<string, CompareResult>>({})

  useEffect(() => {
    if (selected.length || available.length === 0) return
    setSelected(available.slice(0, 2).map((model) => model.id))
  }, [available, selected.length])

  useEffect(() => {
    void api.ragTags()
      .then((tags) => setRagTags(tags.map((tag) => tag.name)))
      .catch(() => setRagTags([]))
  }, [])

  function toggleModel(id: string) {
    setSelected((current) => current.includes(id)
      ? current.filter((item) => item !== id)
      : [...current, id])
  }

  function toggleTag(tag: string) {
    setSelectedTags((current) => current.includes(tag)
      ? current.filter((item) => item !== tag)
      : [...current, tag])
  }

  function updateResult(modelId: string, patch: Partial<CompareResult>) {
    setResults((current) => ({
      ...current,
      [modelId]: {
        ...current[modelId],
        modelId,
        content: current[modelId]?.content ?? '',
        status: current[modelId]?.status ?? 'idle',
        ...patch,
      },
    }))
  }

  async function runOne(modelId: string) {
    updateResult(modelId, { content: '', status: 'running', error: undefined, sources: undefined, usage: undefined })
    try {
      await api.streamComplete({
        messages: [{ role: 'user', content: prompt.trim() }],
        model_id: modelId,
        pattern_id: 'single_chat',
        use_docs: useDocs || undefined,
        use_memory: useMemory || undefined,
        use_web: useWeb || undefined,
        doc_tags: useDocs && selectedTags.length ? selectedTags : undefined,
        fetch_urls: parseUrls(fetchUrlText).length ? parseUrls(fetchUrlText) : undefined,
      }, (ev: StreamEvent) => {
        if (ev.type === 'status' && ev.data?.phase === 'sources') {
          updateResult(modelId, { sources: ev.data.sources as GroundingSource[] })
          return
        }
        if (ev.type === 'status' && ev.data?.phase === 'usage') {
          updateResult(modelId, { usage: ev.data.usage as UsageTelemetry })
          return
        }
        if (ev.type === 'token') {
          setResults((current) => {
            const existing = current[modelId] ?? { modelId, content: '', status: 'running' as CompareStatus }
            return { ...current, [modelId]: { ...existing, content: existing.content + ev.text, status: 'running' } }
          })
          return
        }
        if (ev.type === 'error') {
          updateResult(modelId, { status: 'error', error: ev.text || 'model failed' })
        }
      })
      setResults((current) => {
        const existing = current[modelId]
        if (!existing || existing.status === 'error') return current
        return { ...current, [modelId]: { ...existing, status: 'done' } }
      })
    } catch (error) {
      updateResult(modelId, { status: 'error', error: (error as Error).message })
    }
  }

  async function runCompare() {
    const text = prompt.trim()
    if (!text) return
    if (!selected.length) {
      toast.error('Select at least one model.')
      return
    }
    setRunning(true)
    setResults(Object.fromEntries(selected.map((modelId) => [modelId, { modelId, content: '', status: 'running' as CompareStatus }])))
    await Promise.all(selected.map((modelId) => runOne(modelId)))
    setRunning(false)
  }

  const orderedResults = selected.map((modelId) => results[modelId]).filter(Boolean)
  const byId = new Map(models.map((model) => [model.id, model]))

  return (
    <main className="flex h-full min-w-0 flex-1 overflow-hidden">
      <aside className="flex w-[360px] shrink-0 flex-col border-r border-border bg-card p-4 max-xl:w-[320px] max-lg:hidden">
        <div className="mb-3 flex items-center gap-2">
          <Columns2 className="size-4 text-primary" />
          <h1 className="text-base font-semibold">Compare models</h1>
          <Badge variant="outline" className="ml-auto">{selected.length}</Badge>
        </div>
        <ModelMultiList models={models} selected={selected} onToggle={toggleModel} />
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <header className="border-b border-border px-5 py-4 max-lg:px-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-xl font-semibold">Compare</h1>
              <p className="mt-1 text-sm text-muted-foreground">Run one prompt against selected models in parallel.</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                className="gap-1.5"
                disabled={!orderedResults.length}
                onClick={() => exportMarkdown(prompt.trim(), orderedResults, models)}
              >
                <Download className="size-4" />
                Export
              </Button>
              <Button className="gap-1.5" disabled={running || !prompt.trim() || !selected.length} onClick={() => void runCompare()}>
                {running ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
                {running ? 'Running' : 'Run'}
              </Button>
            </div>
          </div>
          <details className="mt-3 rounded-lg border border-border bg-background/45 p-3 lg:hidden">
            <summary className="cursor-pointer text-sm font-medium">
              Models selected: {selected.length}
            </summary>
            <div className="mt-3">
              <ModelMultiList models={models} selected={selected} onToggle={toggleModel} />
            </div>
          </details>
          <div className="mt-4 grid gap-3 xl:grid-cols-[1fr_320px]">
            <Textarea
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              placeholder="Ask the exact same prompt of every selected model..."
              className="min-h-[96px] resize-y"
            />
            <div className="space-y-2 rounded-lg border border-border bg-background/45 p-3">
              <label className="flex items-center justify-between gap-3 text-sm">
                <span className="flex items-center gap-2"><BookOpen className="size-4 text-primary" /> Knowledge</span>
                <Switch checked={useDocs} onCheckedChange={setUseDocs} />
              </label>
              {ragTags.length > 0 && (
                <div className="flex max-h-20 flex-wrap gap-1 overflow-y-auto pr-1">
                  <button
                    type="button"
                    onClick={() => setSelectedTags([])}
                    className={cn('rounded-full border px-2 py-0.5 text-xs', selectedTags.length === 0 ? 'border-primary bg-primary/15 text-primary' : 'border-border text-muted-foreground')}
                  >
                    All
                  </button>
                  {ragTags.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => toggleTag(tag)}
                      className={cn('rounded-full border px-2 py-0.5 text-xs', selectedTags.includes(tag) ? 'border-primary bg-primary/15 text-primary' : 'border-border text-muted-foreground hover:text-foreground')}
                    >
                      {tag}
                    </button>
                  ))}
                </div>
              )}
              <label className="flex items-center justify-between gap-3 text-sm">
                <span className="flex items-center gap-2"><Globe className="size-4 text-primary" /> Web search</span>
                <Switch checked={useWeb} onCheckedChange={setUseWeb} />
              </label>
              <label className="flex items-center justify-between gap-3 text-sm">
                <span className="flex items-center gap-2"><Brain className="size-4 text-primary" /> Memory</span>
                <Switch checked={useMemory} onCheckedChange={setUseMemory} />
              </label>
              <Textarea
                value={fetchUrlText}
                onChange={(event) => setFetchUrlText(event.target.value)}
                placeholder="Fetch URLs (optional, one per line)"
                className="min-h-[58px] resize-y text-sm"
              />
            </div>
          </div>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto p-5 max-lg:p-4">
          <div className="mb-3 flex flex-wrap gap-1.5 lg:hidden">
            {selected.map((id) => {
              const model = byId.get(id)
              return (
                <Badge key={id} variant="secondary" className="gap-1.5">
                  {model?.label ?? shortModelId(id)}
                  <button type="button" onClick={() => toggleModel(id)} aria-label={`Remove ${model?.label ?? id}`}>
                    <X className="size-3" />
                  </button>
                </Badge>
              )
            })}
          </div>
          {orderedResults.length === 0 ? (
            <div className="flex h-full items-center justify-center text-center text-muted-foreground">
              <div>
                <Columns2 className="mx-auto mb-3 size-8 text-primary" />
                <div className="text-sm">Select models, enter a prompt, then run a comparison.</div>
              </div>
            </div>
          ) : (
            <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(300px,1fr))]">
              {orderedResults.map((result) => {
                const model = byId.get(result.modelId)
                return (
                  <article key={result.modelId} className="flex min-h-[260px] flex-col rounded-lg border border-border bg-card p-4">
                    <div className="mb-3 flex items-start gap-2">
                      <div className="min-w-0 flex-1">
                        <h2 className="truncate text-sm font-semibold">{model?.label ?? result.modelId}</h2>
                        <div className="truncate text-xs text-muted-foreground">{model ? routeDetail(model) : result.modelId}</div>
                      </div>
                      <Badge variant={result.status === 'error' ? 'destructive' : result.status === 'done' ? 'secondary' : 'outline'}>
                        {result.status === 'running' ? 'running' : result.status}
                      </Badge>
                    </div>
                    <div className="mb-3 flex flex-wrap gap-1">
                      {model && <Badge variant="outline">{routeLabel(model)}</Badge>}
                      {model?.provider && <Badge variant="secondary">{model.provider}</Badge>}
                    </div>
                    <div className="min-h-0 flex-1 whitespace-pre-wrap text-sm leading-relaxed">
                      {result.error ? (
                        <span className="text-red-300">⚠ {result.error}</span>
                      ) : result.content ? (
                        result.content
                      ) : result.status === 'running' ? (
                        <span className="animate-pulse text-primary">▍</span>
                      ) : (
                        <span className="text-muted-foreground">No answer.</span>
                      )}
                    </div>
                    <SourcesStrip sources={result.sources} />
                    <UsageStrip usage={result.usage} />
                  </article>
                )
              })}
            </div>
          )}
        </div>
      </section>
    </main>
  )
}
