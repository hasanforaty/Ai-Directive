import { useEffect, useMemo, useState } from 'react'
import { Download, Loader2, Search, Sparkles } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { CoStormScaffoldResult, Model } from '../types'
import { routeDetail } from '@/lib/modelDisplay'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { ModelSelector } from './ModelSelector'
import { Markdown } from './Markdown'

function splitSources(value: string): string[] {
  const seen = new Set<string>()
  return value.split('\n').map((line) => line.trim()).filter((line) => {
    if (!line || seen.has(line)) return false
    seen.add(line)
    return true
  })
}

function exportScaffold(result: CoStormScaffoldResult) {
  const lines = [
    `# Co-STORM Scaffold`,
    '',
    `Question: ${result.question}`,
    `Model: ${result.model_id}`,
    `Perspectives: ${result.perspective_count}`,
    `Source notes: ${result.source_count}`,
    '',
    result.scaffold,
    '',
  ]
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `co-storm-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.md`
  a.click()
  URL.revokeObjectURL(url)
}

export function ResearchPage({ models }: { models: Model[] }) {
  const available = useMemo(() => models.filter((model) => model.chat && model.available), [models])
  const [modelId, setModelId] = useState('')
  const [question, setQuestion] = useState('')
  const [sources, setSources] = useState('')
  const [perspectiveCount, setPerspectiveCount] = useState(4)
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<CoStormScaffoldResult | null>(null)

  useEffect(() => {
    if (!modelId && available.length) setModelId(available[0].id)
  }, [available, modelId])

  const selectedModel = models.find((model) => model.id === modelId)
  const sourceList = splitSources(sources)
  const canRun = Boolean(modelId && question.trim() && !running)

  async function run() {
    if (!canRun) return
    setRunning(true)
    try {
      const next = await api.coStormScaffold({
        model_id: modelId,
        question: question.trim(),
        sources: sourceList,
        perspective_count: perspectiveCount,
      })
      setResult(next)
    } catch (error) {
      toast.error((error as Error).message)
    } finally {
      setRunning(false)
    }
  }

  return (
    <main className="flex h-full min-w-0 flex-1 flex-col overflow-hidden">
      <header className="border-b border-border px-6 py-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Research</h1>
            <p className="mt-1 text-sm text-muted-foreground">Co-STORM scaffold for expert perspectives, evidence gaps, and report outlines.</p>
          </div>
          {result && (
            <Button variant="outline" onClick={() => exportScaffold(result)} className="gap-2">
              <Download className="size-4" />
              Export
            </Button>
          )}
        </div>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(340px,440px)_1fr] overflow-hidden max-xl:grid-cols-1">
        <section className="overflow-y-auto border-r border-border p-5 max-xl:border-r-0 max-xl:border-b">
          <div className="space-y-5">
            <div className="space-y-2">
              <label className="text-sm font-medium">Model</label>
              <ModelSelector
                value={modelId}
                onChange={setModelId}
                models={models}
                placeholder="Select research model"
                className="w-full"
              />
              <p className="text-xs text-muted-foreground">{selectedModel ? routeDetail(selectedModel) : 'No model selected'}</p>
            </div>

            <div className="space-y-2">
              <label className="text-sm font-medium">Research question</label>
              <Textarea
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                placeholder="What should we investigate?"
                className="min-h-28 resize-y"
              />
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-3">
                <label className="text-sm font-medium">Source notes</label>
                <span className="text-xs text-muted-foreground">{sourceList.length} note{sourceList.length === 1 ? '' : 's'}</span>
              </div>
              <Textarea
                value={sources}
                onChange={(event) => setSources(event.target.value)}
                placeholder="One note, snippet, or URL per line"
                className="min-h-36 resize-y"
              />
            </div>

            <div className="grid grid-cols-[1fr_88px] items-end gap-3">
              <div>
                <label className="text-sm font-medium">Expert perspectives</label>
                <p className="mt-1 text-xs text-muted-foreground">Clamped to 2-8 by the backend.</p>
              </div>
              <Input
                type="number"
                min={2}
                max={8}
                value={perspectiveCount}
                onChange={(event) => setPerspectiveCount(Number(event.target.value))}
              />
            </div>

            <Button onClick={run} disabled={!canRun} className="w-full gap-2">
              {running ? <Loader2 className="size-4 animate-spin" /> : <Search className="size-4" />}
              Run scaffold
            </Button>
          </div>
        </section>

        <section className="min-h-0 overflow-y-auto p-5">
          {result ? (
            <div className="mx-auto max-w-4xl space-y-4">
              <div className="rounded-md border border-border bg-card p-4">
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span className="rounded-md bg-secondary px-2 py-1">{result.perspective_count} perspectives</span>
                  <span className="rounded-md bg-secondary px-2 py-1">{result.source_count} source notes</span>
                  <span className="rounded-md bg-secondary px-2 py-1">{result.model_id}</span>
                </div>
                <h2 className="mt-3 text-lg font-semibold">{result.question}</h2>
              </div>
              <div className="rounded-md border border-border bg-card p-5">
                <Markdown text={result.scaffold} />
              </div>
            </div>
          ) : (
            <div className="flex h-full min-h-[420px] items-center justify-center rounded-md border border-dashed border-border bg-card/40 p-8 text-center">
              <div className="max-w-md">
                <Sparkles className="mx-auto mb-3 size-7 text-primary" />
                <div className="text-base font-medium">No scaffold yet</div>
                <p className="mt-1 text-sm text-muted-foreground">Choose a model, add a research question, and run the scaffold.</p>
              </div>
            </div>
          )}
        </section>
      </div>
    </main>
  )
}
