import { useEffect, useMemo, useState } from 'react'
import { CheckCircle2, ChevronDown, ChevronRight, Cloud, Download, Search, X } from 'lucide-react'
import { api } from '../api'
import { downloads, useDownloads } from '../downloadStore'
import { PathField } from './PathPicker'
import { MemoryPanel } from './MemoryPanel'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import type { CloudModel, HfFile, HfRepo, Library, LibraryModel, SearchResult } from '../types'
import { capabilityLabels, routeDecisionLabels, routeDetail, routeLabel } from '@/lib/modelDisplay'

const FIT_LABEL: Record<string, string> = {
  ok: 'fits well', tight: 'tight', over: "won't fit", unknown: 'size unknown',
}
const FIT_CLASS: Record<string, string> = {
  ok: 'bg-emerald-500/15 text-emerald-400',
  tight: 'bg-amber-500/15 text-amber-400',
  over: 'bg-red-500/15 text-red-400',
  unknown: 'bg-secondary text-muted-foreground',
}

const CLOUD_PROVIDER_LABEL: Record<string, string> = {
  ollama: 'Ollama Cloud', openai: 'OpenAI', anthropic: 'Anthropic', gemini: 'Gemini', openrouter: 'OpenRouter', agentrouter: 'AgentRouter',
}

function cloudProviderLabel(provider: string, labels: Record<string, string> = {}): string {
  return labels[provider] ?? CLOUD_PROVIDER_LABEL[provider] ?? provider
}

// A small pill (tags, provenance, cloud markers).
function Pill({ className, title, children }: { className?: string; title?: string; children: React.ReactNode }) {
  return (
    <span title={title} className={cn('inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium', className)}>
      {children}
    </span>
  )
}

interface Props {
  onChanged: () => void // refresh chat model pickers after install/remove
}

export function ModelsPage({ onChanged }: Props) {
  const [lib, setLib] = useState<Library | null>(null)
  const dl = useDownloads() // shared store — downloads persist across page changes
  const [notice, setNotice] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)

  const [purpose, setPurpose] = useState<string | null>(null)
  const [family, setFamily] = useState<string | null>(null)

  const [query, setQuery] = useState('')
  const [searching, setSearching] = useState(false)
  const [results, setResults] = useState<SearchResult[] | null>(null)
  const [searchError, setSearchError] = useState<string | null>(null)

  const [importName, setImportName] = useState('')
  const [importPath, setImportPath] = useState('')
  const [importProjector, setImportProjector] = useState('')
  const [importing, setImporting] = useState(false)
  const [importStatus, setImportStatus] = useState<string | null>(null)

  const [dlName, setDlName] = useState('')
  const [dlUrl, setDlUrl] = useState('')
  const [dlProjUrl, setDlProjUrl] = useState('')
  const [downloading, setDownloading] = useState(false)
  const [dlStatus, setDlStatus] = useState<string | null>(null)
  const [dlActive, setDlActive] = useState<string | null>(null) // URL currently downloading
  const [showRawUrl, setShowRawUrl] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)

  // Hugging Face GGUF discovery
  const [hfQuery, setHfQuery] = useState('')
  const [hfResults, setHfResults] = useState<HfRepo[] | null>(null)
  const [hfSearching, setHfSearching] = useState(false)
  const [hfError, setHfError] = useState<string | null>(null)
  const [hfFiles, setHfFiles] = useState<Record<string, HfFile[]>>({}) // repo -> files
  const [hfOpen, setHfOpen] = useState<string | null>(null)            // expanded repo
  const [hfProj, setHfProj] = useState<Record<string, string>>({})     // repo -> projector URL

  const [cloud, setCloud] = useState<CloudModel[]>([])
  const [togglingCloud, setTogglingCloud] = useState<string | null>(null)
  const [cloudQuery, setCloudQuery] = useState('')
  const [cloudProvider, setCloudProvider] = useState('__all__')
  const [cloudPricing, setCloudPricing] = useState('__all__')
  const [cloudCapability, setCloudCapability] = useState('__all__')
  const cloudProviderLabels = useMemo(
    () => cloud.reduce((acc, m) => {
      if (m.provider_label) acc[m.provider] = m.provider_label
      return acc
    }, {} as Record<string, string>),
    [cloud],
  )
  const cloudProviders = useMemo(
    () => Array.from(new Set(cloud.map((m) => m.provider))).sort((a, b) => cloudProviderLabel(a, cloudProviderLabels).localeCompare(cloudProviderLabel(b, cloudProviderLabels))),
    [cloud, cloudProviderLabels],
  )
  const cloudProviderStats = useMemo(
    () => cloudProviders.map((provider) => {
      const models = cloud.filter((m) => m.provider === provider)
      return {
        provider,
        total: models.length,
        active: models.filter((m) => m.enabled).length,
      }
    }),
    [cloud, cloudProviders],
  )
  const anyCloudFilter = cloudQuery.trim() !== '' || cloudProvider !== '__all__' || cloudPricing !== '__all__' || cloudCapability !== '__all__'
  const filteredCloud = useMemo(() => {
    const q = cloudQuery.trim().toLowerCase()
    return cloud.filter((m) => {
      const matchesQuery = !q || [m.label, m.id, m.provider, routeDetail(m), m.upstream_provider ?? ''].some((v) => v.toLowerCase().includes(q))
      const matchesProvider = cloudProvider === '__all__' || m.provider === cloudProvider
      const matchesPricing = cloudPricing === '__all__'
        || (cloudPricing === 'free' && m.free)
        || (cloudPricing === 'paid' && m.paid)
      const matchesCapability = cloudCapability === '__all__'
        || (cloudCapability === 'tools' && m.tools)
        || (cloudCapability === 'vision' && m.vision)
        || (cloudCapability === 'text' && !m.vision)
      return matchesQuery && matchesProvider && matchesPricing && matchesCapability
    })
  }, [cloud, cloudCapability, cloudPricing, cloudProvider, cloudQuery])
  const cloudByProvider = useMemo(
    () => filteredCloud.reduce((acc, m) => { (acc[m.provider] ||= []).push(m); return acc }, {} as Record<string, CloudModel[]>),
    [filteredCloud],
  )

  async function load() { setLib(await api.library()) }
  async function loadCloud() {
    try { setCloud(await api.cloudModels()) } catch { /* no key / unreachable — section just hides */ }
  }
  useEffect(() => { void load(); void loadCloud() }, [])

  async function toggleCloud(m: CloudModel) {
    if (!m.enabled && m.paid && !confirm(`Activate paid model ${m.label}? Your provider may charge for requests to this model.`)) return
    setTogglingCloud(m.id)
    try {
      await api.setCloudModel(m.id, !m.enabled)
      setCloud((prev) => prev.map((c) => c.id === m.id ? { ...c, enabled: !c.enabled } : c))
      onChanged()
    } finally {
      setTogglingCloud(null)
    }
  }

  // Refresh the list whenever a download finishes (even one started elsewhere).
  useEffect(() => { if (dl.completedCount) { void load(); onChanged() } }, [dl.completedCount]) // eslint-disable-line react-hooks/exhaustive-deps
  // Surface download success/error in the notice area.
  useEffect(() => { if (dl.lastResult) setNotice({ kind: dl.lastResult.kind, text: dl.lastResult.text }) }, [dl.lastResult])

  const listNames = useMemo(() => new Set(lib?.models.map((m) => m.name) ?? []), [lib])

  const filtered = useMemo(() => {
    if (!lib) return []
    return lib.models.filter(
      (m) => (!purpose || m.tags.includes(purpose)) && (!family || m.family === family),
    )
  }, [lib, purpose, family])
  const activeDownloadCount = Object.keys(dl.active).length
  const pausedDownloadCount = Object.keys(dl.paused).length

  // Downloads (with pause/resume/cancel) live in the shared store so they keep
  // running and stay controllable when you switch pages. See downloadStore.ts.

  async function uninstall(name: string) {
    if (!confirm(`Uninstall ${name}? This deletes the downloaded files but keeps it in your list.`)) return
    await api.removeModel(name)
    await load(); onChanged()
  }

  async function forget(name: string) {
    if (!confirm(`Remove ${name} from your list? (Downloaded files, if any, are kept.)`)) return
    await api.forgetModel(name)
    await load()
  }

  // --- add / search ---
  async function addByName(name: string) {
    const n = name.trim()
    if (!n) return
    await api.addToLibrary({ name: n })
    setQuery(''); setResults(null)
    setNotice({ kind: 'success', text: `Added ${n} to your list. Click Download when ready.` })
    await load()
  }

  async function addResult(r: SearchResult) {
    await api.addToLibrary({ name: r.name, label: r.label, description: r.description, tags: r.tags, family: r.family })
    await load()
  }

  async function runSearch() {
    const q = query.trim()
    if (!q) return
    setSearching(true); setSearchError(null)
    try {
      const res = await api.searchLibrary(q)
      setResults(res.results)
      if (!res.ok) setSearchError('Live search is unavailable (offline). You can still add by exact name.')
    } catch {
      setResults([]); setSearchError('Live search failed. You can still add by exact name.')
    } finally {
      setSearching(false)
    }
  }

  async function runImport() {
    const name = importName.trim()
    const path = importPath.trim()
    const projector = importProjector.trim() || null
    if (!name || !path) return
    setImporting(true); setImportStatus('starting…'); setNotice(null)
    let errored = false
    try {
      await api.streamImport(name, path, projector, (ev) => {
        if (ev.type === 'progress') setImportStatus(ev.status ?? 'working…')
        else if (ev.type === 'error') { errored = true; setNotice({ kind: 'error', text: ev.text ?? 'Import failed.' }) }
      })
    } catch (e) {
      errored = true; setNotice({ kind: 'error', text: (e as Error).message })
    } finally {
      setImporting(false); setImportStatus(null)
      if (!errored) {
        await api.addToLibrary({ name }) // put the imported model in the list
        setNotice({ kind: 'success', text: `Imported ${name}.` })
        setImportName(''); setImportPath('')
        await load(); onChanged()
      }
    }
  }

  // Shared download engine: fetch a .gguf (+ optional projector) by URL, then
  // register it. Used by both the HF picker and the advanced raw-URL form.
  async function doDownload(name: string, url: string, projUrl: string | null): Promise<boolean> {
    if (!name || !url || downloading) return false
    setDownloading(true); setDlActive(url); setDlStatus('starting…'); setNotice(null)
    let errored = false
    try {
      await api.streamDownload(name, url, projUrl, (ev) => {
        if (ev.type === 'progress') setDlStatus(ev.status ?? 'working…')
        else if (ev.type === 'error') { errored = true; setNotice({ kind: 'error', text: ev.text ?? 'Download failed.' }) }
      })
    } catch (e) {
      errored = true; setNotice({ kind: 'error', text: (e as Error).message })
    } finally {
      setDownloading(false); setDlActive(null); setDlStatus(null)
      if (!errored) {
        await api.addToLibrary({ name }) // put the downloaded model in the list
        setNotice({ kind: 'success', text: `Downloaded ${name}.` })
        await load(); onChanged()
      }
    }
    return !errored
  }

  async function runDownload() {
    const ok = await doDownload(dlName.trim(), dlUrl.trim(), dlProjUrl.trim() || null)
    if (ok) { setDlName(''); setDlUrl(''); setDlProjUrl('') }
  }

  async function runHfSearch() {
    const q = hfQuery.trim()
    if (!q) return
    setHfSearching(true); setHfError(null); setHfOpen(null)
    try {
      const res = await api.hfSearch(q)
      setHfResults(res.results)
      if (!res.ok) setHfError('Hugging Face search is unavailable (offline).')
    } catch {
      setHfResults([]); setHfError('Hugging Face search failed.')
    } finally {
      setHfSearching(false)
    }
  }

  async function toggleHfRepo(repo: string) {
    if (hfOpen === repo) { setHfOpen(null); return }
    setHfOpen(repo)
    if (!hfFiles[repo]) {
      const res = await api.hfFiles(repo)
      setHfFiles((m) => ({ ...m, [repo]: res.files }))
      const mm = res.files.filter((f) => f.is_mmproj) // auto-pick a lone projector
      if (mm.length === 1) setHfProj((m) => ({ ...m, [repo]: mm[0].url }))
    }
  }

  // Suggest a model name from the repo + quant, e.g. "phi-4:q4_k_m".
  function suggestName(repo: string, f: HfFile): string {
    const base = (repo.split('/').pop() ?? repo).replace(/[-_]?GGUF$/i, '').toLowerCase()
    return `${base}:${(f.quant ?? 'gguf').toLowerCase()}`
  }

  async function downloadHfFile(repo: string, f: HfFile) {
    const proj = hfProj[repo] && hfProj[repo] !== f.url ? hfProj[repo] : null
    await doDownload(suggestName(repo, f), f.url, proj)
  }

  async function loadPopular() {
    setSearching(true); setSearchError(null)
    try {
      const res = await api.popularLibrary()
      setResults(res.results)
      if (!res.ok) setSearchError('Could not reach ollama.com (offline). You can still add by exact name.')
    } catch {
      setResults([]); setSearchError('Could not load popular models.')
    } finally {
      setSearching(false)
    }
  }

  if (!lib) return <div className="h-full w-full min-w-0 overflow-y-auto p-7 max-lg:p-4"><p className="text-muted-foreground">Loading library…</p></div>

  const inputCls = 'h-9 min-w-[240px] flex-1'

  return (
    <div className="h-full w-full min-w-0 overflow-y-auto px-7 py-6 [scrollbar-gutter:stable] max-lg:p-4">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-5">
        <div>
          <h1 className="text-xl font-semibold">Models</h1>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Your model list. <b className="text-foreground">{lib.host_ram_gb}GB RAM</b>
            {!lib.ollama_reachable && <span className="text-red-400"> · Ollama not reachable — start it to download</span>}
          </p>
        </div>
      </div>

      <Tabs defaultValue="installed">
        <TabsList className="mb-4">
          <TabsTrigger value="installed">My models</TabsTrigger>
          <TabsTrigger value="add">Add</TabsTrigger>
          {cloud.length > 0 && <TabsTrigger value="cloud">Cloud</TabsTrigger>}
        </TabsList>

      {(activeDownloadCount > 0 || pausedDownloadCount > 0) && (
        <div className="mb-5 rounded-xl border border-primary/40 bg-primary/10 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-medium text-primary">Model downloads</div>
              <div className="mt-0.5 text-xs text-muted-foreground">
                {activeDownloadCount > 0 && `${activeDownloadCount} active`}
                {activeDownloadCount > 0 && pausedDownloadCount > 0 && ' · '}
                {pausedDownloadCount > 0 && `${pausedDownloadCount} paused`}
              </div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {Object.entries(dl.active).map(([name, d]) => (
                <Pill key={name} className="bg-primary/15 text-primary">{name} · {d.percent >= 0 ? `${d.percent}%` : d.status}</Pill>
              ))}
              {Object.entries(dl.paused).map(([name, d]) => (
                <Pill key={name} className="bg-amber-500/15 text-amber-400">{name} · paused{d.percent >= 0 ? ` ${d.percent}%` : ''}</Pill>
              ))}
            </div>
          </div>
        </div>
      )}

        <TabsContent value="add" className="mt-0">
        <div className="space-y-3 rounded-xl border border-border bg-card p-4">
          <div className="flex flex-wrap gap-2">
            <Input
              value={query}
              placeholder="Search the Ollama library, or type an exact name to add"
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && runSearch()}
              className={inputCls}
            />
            <Button className="gap-1.5" onClick={runSearch} disabled={!query.trim() || searching}>
              <Search className="size-4" />
              {searching ? 'Searching…' : 'Search'}
            </Button>
            <Button variant="secondary" onClick={loadPopular} disabled={searching}>Popular</Button>
            <Button variant="secondary" onClick={() => addByName(query)} disabled={!query.trim()}>Add by name</Button>
          </div>
          <p className="text-xs text-muted-foreground">
            Live from <a className="text-primary underline" href="https://ollama.com/library" target="_blank" rel="noreferrer">ollama.com/library</a> (the official source).
            Try <b>Popular</b> for the latest, or search e.g. <code>qwen3</code>, <code>glm</code>.
          </p>
          {searchError && <p className="text-xs text-muted-foreground">{searchError}</p>}
          {searching && (
            <div className="rounded-lg border border-border bg-secondary/30 p-3 text-sm text-muted-foreground">
              Searching Ollama library…
            </div>
          )}
          {results && results.length > 0 && (
            <div className="overflow-hidden rounded-lg border border-border">
              <div className="sticky top-0 flex items-center justify-between gap-2 border-b border-border bg-secondary/60 px-3 py-2">
                <span className="text-sm font-medium">Ollama results <span className="font-normal text-muted-foreground">· {results.length} found</span></span>
                <button onClick={() => setResults(null)} className="text-xs text-muted-foreground hover:text-foreground">Clear</button>
              </div>
              <div className="max-h-[60vh] overflow-y-auto">
              {results.map((r) => (
                <div key={r.name} className="flex items-center justify-between gap-3 border-b border-border bg-secondary/30 px-3 py-3 last:border-b-0">
                  <div className="min-w-0">
                    <span className="text-sm font-medium">{r.label}</span>{' '}
                    <code className="text-xs text-muted-foreground">{r.name}</code>
                    {r.cloud && <Pill className="ml-1.5 bg-amber-500/15 text-amber-400" title="Runs on Ollama Cloud — there is no local file to download">cloud only</Pill>}
                    {r.description && <div className="truncate text-xs text-muted-foreground">{r.description}</div>}
                    <div className="mt-1 flex flex-wrap gap-1">
                      {r.family && <Pill className="border border-border text-muted-foreground">{r.family}</Pill>}
                      {r.tags.slice(0, 4).map((t) => <Pill key={t} className="bg-background/60 text-muted-foreground">{t}</Pill>)}
                    </div>
                  </div>
                  {r.cloud ? (
                    <span className="shrink-0 text-xs text-amber-400/80" title="Cloud models run on Ollama's servers — no local download. Add an Ollama Cloud key in Settings, then activate them under “Ollama Cloud” above.">cloud · via key</span>
                  ) : (
                    <Button size="sm" variant={listNames.has(r.name) ? 'secondary' : 'default'} className="shrink-0 gap-1.5" onClick={() => addResult(r)} disabled={listNames.has(r.name)}>
                      {listNames.has(r.name) && <CheckCircle2 className="size-3.5" />}
                      {listNames.has(r.name) ? 'In list' : 'Add'}
                    </Button>
                  )}
                </div>
              ))}
              </div>
            </div>
          )}
          {results && results.length === 0 && !searchError && !searching && (
            <div className="rounded-lg border border-border bg-secondary/30 p-3 text-sm text-muted-foreground">
              No Ollama models matched that search. You can still use Add by name for an exact model id.
            </div>
          )}

          <button
            type="button"
            className="flex items-center gap-1.5 text-sm font-medium text-muted-foreground hover:text-foreground"
            onClick={() => setShowAdvanced((v) => !v)}
          >
            {showAdvanced ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
            Advanced: import a file or download from Hugging Face
          </button>
          {showAdvanced && (<>
          <div className="rounded-lg border border-border p-3.5">
            <div className="mb-2 text-sm font-medium">Or import a model file (.gguf)</div>
            <div className="flex flex-wrap items-center gap-2">
              <Input value={importName} placeholder="Name it, or pick an existing model" list="lib-model-names"
                onChange={(e) => setImportName(e.target.value)} className={inputCls} />
              <datalist id="lib-model-names">
                {lib.models.filter((m) => !m.installed).map((m) => <option key={m.name} value={m.name} />)}
              </datalist>
              <PathField value={importPath} onChange={setImportPath} mode="file" ext={['.gguf']}
                placeholder="Path to .gguf (Docker: /imports/model.gguf)" title="Choose a .gguf model file" />
              <PathField value={importProjector} onChange={setImportProjector} mode="file" ext={['.gguf']}
                placeholder="Vision projector mmproj .gguf (optional)" title="Choose the mmproj projector file" />
              <Button onClick={runImport} disabled={importing || !importName.trim() || !importPath.trim()}>
                {importing ? 'Importing…' : 'Import file'}
              </Button>
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {importStatus
                ? importStatus
                : 'To fill a model already in your list, pick its exact name (e.g. qwen2.5-coder:7b) — otherwise you get a separate entry.'}
            </p>
          </div>

          <div className="rounded-lg border border-border p-3.5">
            <div className="mb-2 text-sm font-medium">Or download a GGUF from Hugging Face</div>
            <div className="flex flex-wrap gap-2">
              <Input
                value={hfQuery}
                placeholder="Search Hugging Face for GGUF models, e.g. qwen2.5-coder, phi-4"
                onChange={(e) => setHfQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && runHfSearch()}
                className={inputCls}
              />
              <Button className="gap-1.5" onClick={runHfSearch} disabled={!hfQuery.trim() || hfSearching}>
                <Search className="size-4" />
                {hfSearching ? 'Searching…' : 'Search'}
              </Button>
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              {dlStatus ?? 'Pick a model, choose a quant (Q4_K_M is the recommended balance), and download — no URL needed. Vision models pair a projector automatically.'}
            </p>
            {hfError && <p className="text-xs text-muted-foreground">{hfError}</p>}
            {hfSearching && (
              <div className="mt-2 rounded-lg border border-border bg-secondary/30 p-3 text-sm text-muted-foreground">
                Searching Hugging Face GGUF repositories…
              </div>
            )}

            {hfResults && hfResults.length > 0 && (
              <div className="mt-2 space-y-2">
                <div className="flex items-center justify-between gap-2 rounded-lg border border-border bg-secondary/50 px-3 py-2">
                  <span className="text-sm font-medium">Hugging Face results</span>
                  <span className="text-xs text-muted-foreground">{hfResults.length} repos</span>
                </div>
                {hfResults.map((r) => {
                  const files = hfFiles[r.repo]
                  const projectors = files?.filter((f) => f.is_mmproj) ?? []
                  const open = hfOpen === r.repo
                  return (
                    <div key={r.repo} className="overflow-hidden rounded-lg border border-border">
                      <div className="flex items-center justify-between gap-3 bg-secondary/40 px-3 py-2.5">
                        <div className="min-w-0">
                          <span className="text-sm font-medium">{r.label}</span>{' '}
                          <code className="text-xs text-muted-foreground">{r.repo}</code>
                          {r.publisher === 'official' && <Pill className="ml-1.5 bg-emerald-500/15 text-emerald-400" title={`Published by ${r.owner} — the model's own org (first-party)`}>official</Pill>}
                          {r.publisher === 'trusted' && <Pill className="ml-1.5 bg-primary/15 text-primary" title={`${r.owner} — a well-known community GGUF publisher`}>trusted</Pill>}
                          {r.gated && <Pill className="ml-1.5 bg-amber-500/15 text-amber-400" title="Gated/private repo — needs Hugging Face auth to download">gated</Pill>}
                          <div className="text-xs text-muted-foreground">↓ {r.downloads.toLocaleString()} · ♥ {r.likes.toLocaleString()}</div>
                        </div>
                        <Button size="sm" variant="secondary" className="shrink-0 gap-1" onClick={() => toggleHfRepo(r.repo)}>
                          {open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                          {open ? 'Hide files' : 'Show GGUF files'}
                        </Button>
                      </div>

                      {open && (
                        <div className="space-y-2 border-t border-border p-3">
                          {!files && <p className="text-xs text-muted-foreground">Loading files…</p>}
                          {files && files.length === 0 && <p className="text-xs text-muted-foreground">No .gguf files in this repo.</p>}

                          {projectors.length > 0 && (
                            <label className="flex items-center gap-2 text-xs text-muted-foreground">
                              Vision projector (pairs with the model):
                              <Select value={hfProj[r.repo] || ''} onValueChange={(v) => setHfProj((m) => ({ ...m, [r.repo]: v }))}>
                                <SelectTrigger className="h-8 w-[260px]"><SelectValue placeholder="none" /></SelectTrigger>
                                <SelectContent>
                                  {projectors.map((p) => <SelectItem key={p.url} value={p.url}>{p.filename} ({p.size_gb}GB)</SelectItem>)}
                                </SelectContent>
                              </Select>
                            </label>
                          )}

                          {files?.filter((f) => !f.is_mmproj).map((f) => (
                            <div key={f.url} className="flex items-center justify-between gap-3">
                              <div className="min-w-0">
                                <code className="text-xs text-muted-foreground">{f.quant ?? 'GGUF'}</code> · {f.size_gb}GB
                                {f.recommended && <Pill className="ml-1.5 bg-primary/15 text-primary" title="Best size/quality balance for most machines">recommended</Pill>}
                                <div className="truncate text-xs text-muted-foreground">{f.filename}</div>
                              </div>
                              <Button size="sm" className="shrink-0 gap-1.5" onClick={() => downloadHfFile(r.repo, f)} disabled={downloading} title={`Saves as ${suggestName(r.repo, f)}`}>
                                <Download className="size-3.5" />
                                {downloading && dlActive === f.url ? 'Downloading…' : 'Download'}
                              </Button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
            {hfResults && hfResults.length === 0 && !hfError && !hfSearching && (
              <div className="mt-2 rounded-lg border border-border bg-secondary/30 p-3 text-sm text-muted-foreground">
                No GGUF repositories found. Try the model family name, for example qwen, llama, gemma, or phi.
              </div>
            )}

            <button className="mt-2 text-xs font-medium text-primary hover:underline" onClick={() => setShowRawUrl((v) => !v)}>
              {showRawUrl ? 'Hide direct-URL option' : 'Advanced: paste a direct .gguf URL'}
            </button>
            {showRawUrl && (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Input value={dlName} placeholder="Name it, or pick an existing model" list="lib-model-names"
                  onChange={(e) => setDlName(e.target.value)} className={inputCls} />
                <Input value={dlUrl} placeholder="GGUF URL (e.g. https://huggingface.co/…/model.Q4_K_M.gguf)"
                  onChange={(e) => setDlUrl(e.target.value)} className={inputCls} />
                <Input value={dlProjUrl} placeholder="Vision projector mmproj .gguf URL (optional)"
                  onChange={(e) => setDlProjUrl(e.target.value)} className={inputCls} />
                <Button onClick={runDownload} disabled={downloading || !dlName.trim() || !dlUrl.trim()}>
                  {downloading ? 'Downloading…' : 'Download'}
                </Button>
              </div>
            )}
          </div>
          </>)}
        </div>
        </TabsContent>

        <TabsContent value="installed" className="mt-0">
        <MemoryPanel
          installed={[
            ...lib.models.filter((m) => m.installed).map((m) => ({ name: m.name, label: m.label })),
            ...lib.extra_installed.map((m) => ({ name: m.name, label: m.name })),
          ]}
          hostRamGb={lib.host_ram_gb}
          onChanged={onChanged}
        />
        <div className="mb-4 flex flex-wrap items-center gap-2">
        <FilterChip on={!purpose} onClick={() => setPurpose(null)}>All purposes</FilterChip>
        {lib.tags.map((t) => (
          <FilterChip key={t} on={purpose === t} onClick={() => setPurpose(t)}>{t}</FilterChip>
        ))}
        <Select value={family || ''} onValueChange={(v) => setFamily(v === '__all__' ? null : v)}>
          <SelectTrigger className="h-8 w-[160px]"><SelectValue placeholder="All families" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">All families</SelectItem>
            {lib.families.map((f) => <SelectItem key={f} value={f}>{f}</SelectItem>)}
          </SelectContent>
        </Select>
        <span className="text-sm text-muted-foreground">{filtered.length} of {lib.models.length}</span>
      </div>

      {notice && (
        <div className={cn(
          'mb-4 flex items-center justify-between gap-3 rounded-lg border px-3 py-2 text-sm',
          notice.kind === 'error' ? 'border-red-900/60 bg-red-950/40 text-red-300' : 'border-emerald-900/60 bg-emerald-950/30 text-emerald-300',
        )}>
          <span>{notice.text}</span>
          <button onClick={() => { setNotice(null); downloads.clearResult() }} aria-label="Dismiss" className="rounded p-0.5 hover:opacity-70">
            <X className="size-4" />
          </button>
        </div>
      )}

      <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(280px,1fr))]">
        {filtered.map((m) => (
          <ModelCard
            key={m.name} m={m}
            active={dl.active[m.name]} paused={dl.paused[m.name]}
            onDownload={() => downloads.start(m.name)} onPause={() => downloads.pause(m.name)} onCancel={() => downloads.cancel(m.name)}
            onUninstall={() => uninstall(m.name)} onForget={() => forget(m.name)}
          />
        ))}
      </div>
      {filtered.length === 0 && <p className="text-muted-foreground">No models match this filter.</p>}

      {lib.extra_installed.length > 0 && (
        <>
          <h2 className="mb-3 mt-7 font-medium text-muted-foreground">Installed but not in your list</h2>
          <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(280px,1fr))]">
            {lib.extra_installed.map((m) => (
              <div key={m.name} className="flex flex-col gap-2 rounded-xl border border-border bg-card p-3.5">
                <span className="font-medium">{m.name}</span>
                <div className="text-sm text-muted-foreground">Pulled outside the app.</div>
                <div className="mt-auto flex items-center justify-between pt-1">
                  <span className="text-xs text-muted-foreground">{m.installed_size_gb}GB on disk</span>
                  <div className="flex gap-2">
                    <Button size="sm" variant="secondary" onClick={() => addByName(m.name)}>Add to list</Button>
                    <Button size="sm" variant="destructive" onClick={() => uninstall(m.name)}>Uninstall</Button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </>
      )}

        </TabsContent>

        {cloud.length > 0 && (
        <TabsContent value="cloud" className="mt-0">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Cloud className="size-4 text-amber-400" />
            <span className="text-base font-semibold">Cloud models</span>
            <Pill className="bg-amber-500/15 text-amber-400">{cloud.filter((c) => c.enabled).length} active</Pill>
            <span className="ml-auto text-xs text-muted-foreground">{filteredCloud.length} shown · {cloud.length} total · no download</span>
          </div>
          <p className="mb-3 text-xs text-muted-foreground">
            Hosted models from your cloud providers. Free text models can appear by default; paid or specialized entries stay out of pickers until activated.
          </p>
          <div className="mb-3 flex gap-2 overflow-x-auto rounded-lg border border-border bg-secondary/20 p-2">
            <ProviderFilterChip
              active={cloudProvider === '__all__'}
              label="All"
              count={cloud.length}
              activeCount={cloud.filter((m) => m.enabled).length}
              onClick={() => setCloudProvider('__all__')}
            />
            {cloudProviderStats.map((stat) => (
              <ProviderFilterChip
                key={stat.provider}
                active={cloudProvider === stat.provider}
                label={cloudProviderLabel(stat.provider, cloudProviderLabels)}
                count={stat.total}
                activeCount={stat.active}
                onClick={() => setCloudProvider(stat.provider)}
              />
            ))}
          </div>
          <div className="mb-4 grid gap-2 md:grid-cols-[minmax(220px,1fr)_150px_170px_auto]">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={cloudQuery}
                onChange={(e) => setCloudQuery(e.target.value)}
                placeholder="Search cloud models"
                className="pl-8"
              />
            </div>
            <Select value={cloudPricing} onValueChange={setCloudPricing}>
              <SelectTrigger><SelectValue placeholder="Price" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">Any price</SelectItem>
                <SelectItem value="free">Free</SelectItem>
                <SelectItem value="paid">Paid</SelectItem>
              </SelectContent>
            </Select>
            <Select value={cloudCapability} onValueChange={setCloudCapability}>
              <SelectTrigger><SelectValue placeholder="Capability" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">Any capability</SelectItem>
                <SelectItem value="text">Text</SelectItem>
                <SelectItem value="tools">Tools</SelectItem>
                <SelectItem value="vision">Vision</SelectItem>
              </SelectContent>
            </Select>
            <Button
              type="button"
              variant="secondary"
              className="h-10 gap-2"
              disabled={!anyCloudFilter}
              onClick={() => {
                setCloudQuery('')
                setCloudProvider('__all__')
                setCloudPricing('__all__')
                setCloudCapability('__all__')
              }}
            >
              <X className="size-4" />
              Clear
            </Button>
          </div>
          {Object.entries(cloudByProvider).map(([prov, models]) => (
            <div key={prov} className="mb-4 last:mb-0">
              <div className="mb-1.5 flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                <span>{cloudProviderLabel(prov, cloudProviderLabels)}</span>
                <Pill className="border border-border text-muted-foreground">{models.filter((m) => m.enabled).length} active</Pill>
                <Pill className="border border-border text-muted-foreground">{models.length} shown</Pill>
              </div>
              <div className="grid gap-1.5 sm:grid-cols-2">
                {models.map((m) => (
                  <div key={m.id} className={cn('flex items-center gap-2 rounded-lg border px-3 py-2', m.enabled ? 'border-border bg-secondary/30' : 'border-border/50 bg-secondary/10')}>
                    <span className={cn('min-w-0 flex-1', !m.enabled && 'opacity-60')}>
                      <span className="block truncate text-sm font-medium">{m.label}</span>
                      <span className="block truncate text-[11px] text-muted-foreground">{routeDetail(m)} · no download</span>
                      <span className="mt-1 flex flex-wrap gap-1">
                        <Pill className="border border-border text-muted-foreground">{routeLabel(m)}</Pill>
                        {capabilityLabels(m).map((label) => (
                          <Pill
                            key={label}
                            className={
                              label === 'free' ? 'bg-emerald-500/15 text-emerald-400'
                                : label === 'paid' ? 'bg-amber-500/15 text-amber-400'
                                  : label === 'tools' ? 'bg-primary/15 text-primary'
                                    : label === 'vision' ? 'bg-sky-500/15 text-sky-300'
                                      : 'border border-border text-muted-foreground'
                            }
                          >
                            {label}
                          </Pill>
                        ))}
                        {routeDecisionLabels(m).map((label) => (
                          <Pill key={label} className="border border-border text-muted-foreground">
                            {label}
                          </Pill>
                        ))}
                      </span>
                    </span>
                    <Switch
                      checked={m.enabled}
                      disabled={togglingCloud === m.id}
                      aria-label={`${m.enabled ? 'Deactivate' : 'Activate'} ${m.label}`}
                      onCheckedChange={() => void toggleCloud(m)}
                      className="data-[state=unchecked]:border-border data-[state=unchecked]:bg-secondary data-[state=unchecked]:shadow-[0_0_0_1px_rgba(255,255,255,0.08)]"
                    />
                  </div>
                ))}
              </div>
            </div>
          ))}
          {filteredCloud.length === 0 && (
            <div className="rounded-lg border border-border bg-secondary/30 p-3 text-sm text-muted-foreground">
              No cloud models match those filters.
            </div>
          )}
        </TabsContent>
        )}
      </Tabs>
    </div>
  )
}

function FilterChip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      aria-pressed={on}
      className={cn(
        'rounded-full border px-3 py-1 text-sm transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring',
        on ? 'border-primary bg-primary/15 text-foreground' : 'border-border bg-secondary text-muted-foreground hover:bg-accent hover:text-foreground',
      )}
    >
      {children}
    </button>
  )
}

function ProviderFilterChip({
  active,
  label,
  count,
  activeCount,
  onClick,
}: {
  active: boolean
  label: string
  count: number
  activeCount: number
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        'flex min-w-max items-center gap-2 rounded-lg border px-3 py-2 text-left text-xs transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring',
        active ? 'border-primary bg-primary/15 text-foreground' : 'border-border bg-background/50 text-muted-foreground hover:bg-accent hover:text-foreground',
      )}
    >
      <span className="font-medium">{label}</span>
      <span className="rounded-full border border-border/80 px-1.5 py-0.5 text-[10px] text-muted-foreground">{count}</span>
      {activeCount > 0 && (
        <span className="rounded-full bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-400">{activeCount} active</span>
      )}
    </button>
  )
}

function ProgressBar({ percent, paused }: { percent: number; paused?: boolean }) {
  return (
    <div className="h-1.5 overflow-hidden rounded-full bg-secondary">
      <div
        className={cn('h-full rounded-full transition-all', paused ? 'bg-amber-400' : 'bg-primary')}
        style={{ width: `${percent < 0 ? 8 : percent}%` }}
      />
    </div>
  )
}

function ModelCard({
  m, active, paused, onDownload, onPause, onCancel, onUninstall, onForget,
}: {
  m: LibraryModel
  active: { percent: number; status: string } | undefined
  paused: { percent: number; status: string } | undefined
  onDownload: () => void
  onPause: () => void
  onCancel: () => void
  onUninstall: () => void
  onForget: () => void
}) {
  const isPulling = active !== undefined
  const isPaused = !isPulling && paused !== undefined
  const progress = active?.percent
  const status = active?.status
  return (
    <div className={cn(
      'group flex flex-col gap-2 rounded-xl border bg-card p-3.5 transition-colors',
      m.installed ? 'border-primary/40' : 'border-border',
      isPulling && 'border-primary/70 bg-primary/5 shadow-[0_0_0_1px_rgba(109,106,240,0.25)]',
      isPaused && 'border-amber-500/50 bg-amber-500/5',
    )}>
      <div className="flex items-start justify-between gap-2">
        <span className="font-medium leading-tight">{m.label}</span>
        <div className="flex shrink-0 items-center gap-1.5">
          {m.installed && <Pill className="bg-primary/15 text-primary">installed</Pill>}
          {isPulling && <Pill className="bg-primary/15 text-primary">downloading</Pill>}
          {isPaused && <Pill className="bg-amber-500/15 text-amber-400">paused</Pill>}
          <Pill className={FIT_CLASS[m.fit]}>{FIT_LABEL[m.fit]}</Pill>
          <button className="rounded p-0.5 text-muted-foreground opacity-0 transition-opacity hover:text-red-400 focus-visible:opacity-100 group-hover:opacity-100" title="Remove from list" onClick={onForget} aria-label="Remove from list">
            <X className="size-3.5" />
          </button>
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {m.tags.map((t) => <Pill key={t} className="bg-secondary text-muted-foreground">{t}</Pill>)}
        {m.family && <Pill className="border border-border text-muted-foreground">{m.family}</Pill>}
      </div>
      <div className="text-sm text-muted-foreground">{m.description || <span className="text-muted-foreground/70">No description — fills in after download.</span>}</div>

      {isPulling ? (
        <div className="mt-auto space-y-1.5 pt-1">
          <ProgressBar percent={progress!} />
          <div className="flex items-center justify-between">
            <span className="text-xs text-muted-foreground">{status}{progress! >= 0 ? ` · ${progress}%` : ''}</span>
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" onClick={onPause}>Pause</Button>
              <Button size="sm" variant="destructive" onClick={onCancel}>Cancel</Button>
            </div>
          </div>
        </div>
      ) : isPaused ? (
        <div className="mt-auto space-y-1.5 pt-1">
          <ProgressBar percent={paused!.percent} paused />
          <div className="flex items-center justify-between">
            <span className="text-xs text-muted-foreground">paused{paused!.percent >= 0 ? ` at ${paused!.percent}%` : ''}</span>
            <div className="flex gap-2">
              <Button size="sm" onClick={onDownload}>Resume</Button>
              <Button size="sm" variant="destructive" onClick={onCancel}>Cancel</Button>
            </div>
          </div>
        </div>
      ) : (
        <div className="mt-auto flex items-center justify-between pt-1">
          <span className="text-xs text-muted-foreground">
            {m.installed
              ? `${m.installed_size_gb ?? m.size_gb ?? '?'}GB on disk`
              : `${m.size_gb ? `${m.size_gb}GB` : 'size unknown'}${m.min_ram_gb ? ` · needs ${m.min_ram_gb}GB` : ''}`}
          </span>
          {m.installed ? (
            <Button size="sm" variant="destructive" onClick={onUninstall}>Uninstall</Button>
          ) : (
            <Button size="sm" className="gap-1.5" disabled={m.fit === 'over'} onClick={onDownload}>
              <Download className="size-3.5" />
              Download
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
