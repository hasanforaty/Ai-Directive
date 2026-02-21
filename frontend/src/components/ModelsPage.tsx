import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { downloads, useDownloads } from '../downloadStore'
import { PathField } from './PathPicker'
import type { HfFile, HfRepo, Library, LibraryModel, SearchResult } from '../types'

const FIT_LABEL: Record<string, string> = {
  ok: 'fits well', tight: 'tight', over: "won't fit", unknown: 'size unknown',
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

  const [showAdd, setShowAdd] = useState(false)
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

  // Hugging Face GGUF discovery
  const [hfQuery, setHfQuery] = useState('')
  const [hfResults, setHfResults] = useState<HfRepo[] | null>(null)
  const [hfSearching, setHfSearching] = useState(false)
  const [hfError, setHfError] = useState<string | null>(null)
  const [hfFiles, setHfFiles] = useState<Record<string, HfFile[]>>({}) // repo -> files
  const [hfOpen, setHfOpen] = useState<string | null>(null)            // expanded repo
  const [hfProj, setHfProj] = useState<Record<string, string>>({})     // repo -> projector URL

  async function load() { setLib(await api.library()) }
  useEffect(() => { void load() }, [])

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

  if (!lib) return <div className="models-page"><p className="muted">Loading library…</p></div>

  return (
    <div className="models-page">
      <div className="models-head">
        <div>
          <h1>Models</h1>
          <p className="muted">
            Your model list. <b>{lib.host_ram_gb}GB RAM</b>
            {!lib.ollama_reachable && <span className="bad"> · Ollama not reachable — start it to download</span>}
          </p>
        </div>
        <button className="add-toggle" onClick={() => setShowAdd((v) => !v)}>
          {showAdd ? 'Close' : '+ Add models'}
        </button>
      </div>

      {showAdd && (
        <div className="add-panel">
          <div className="custom-pull">
            <input
              value={query}
              placeholder="Search the Ollama library, or type an exact name to add"
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && runSearch()}
            />
            <button onClick={runSearch} disabled={!query.trim() || searching}>{searching ? 'Searching…' : 'Search'}</button>
            <button className="ghost" onClick={loadPopular} disabled={searching}>Popular</button>
            <button className="ghost" onClick={() => addByName(query)} disabled={!query.trim()}>Add by name</button>
          </div>
          <p className="pull-hint muted">
            Live from <a href="https://ollama.com/library" target="_blank" rel="noreferrer">ollama.com/library</a> (the official source).
            Try <b>Popular</b> for the latest, or search e.g. <code>qwen3</code>, <code>glm</code>.
          </p>
          {searchError && <p className="search-note muted">{searchError}</p>}
          {results && results.length > 0 && (
            <div className="search-results">
              {results.map((r) => (
                <div key={r.name} className="search-row">
                  <div>
                    <span className="sr-name">{r.label}</span> <code className="sr-id">{r.name}</code>
                    {r.cloud && (
                      <span className="cloud-badge" title="Runs on Ollama Cloud — there is no local file to download">cloud only</span>
                    )}
                    {r.description && <div className="sr-desc muted">{r.description}</div>}
                  </div>
                  {r.cloud ? (
                    <span className="cloud-note" title="Cloud models run on Ollama's servers and can't be downloaded locally.">can’t download</span>
                  ) : (
                    <button onClick={() => addResult(r)} disabled={listNames.has(r.name)}>
                      {listNames.has(r.name) ? 'In list' : 'Add'}
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
          {results && results.length === 0 && !searchError && <p className="search-note muted">No matches.</p>}

          <div className="import-block">
            <div className="import-title">Or import a model file (.gguf)</div>
            <div className="import-row">
              <input value={importName} placeholder="Name it, or pick an existing model" list="lib-model-names"
                onChange={(e) => setImportName(e.target.value)} />
              <datalist id="lib-model-names">
                {lib.models.filter((m) => !m.installed).map((m) => <option key={m.name} value={m.name} />)}
              </datalist>
              <PathField value={importPath} onChange={setImportPath} mode="file" ext={['.gguf']}
                placeholder="Path to .gguf (Docker: /imports/model.gguf)" title="Choose a .gguf model file" />
              <PathField value={importProjector} onChange={setImportProjector} mode="file" ext={['.gguf']}
                placeholder="Vision projector mmproj .gguf (optional)" title="Choose the mmproj projector file" />
              <button onClick={runImport} disabled={importing || !importName.trim() || !importPath.trim()}>
                {importing ? 'Importing…' : 'Import file'}
              </button>
            </div>
            <p className="pull-hint muted">
              {importStatus
                ? importStatus
                : 'To fill a model already in your list, pick its exact name (e.g. qwen2.5-coder:7b) — otherwise you get a separate entry.'}
            </p>
          </div>

          <div className="import-block">
            <div className="import-title">Or download a GGUF from Hugging Face</div>
            <div className="custom-pull">
              <input
                value={hfQuery}
                placeholder="Search Hugging Face for GGUF models, e.g. qwen2.5-coder, phi-4"
                onChange={(e) => setHfQuery(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && runHfSearch()}
              />
              <button onClick={runHfSearch} disabled={!hfQuery.trim() || hfSearching}>
                {hfSearching ? 'Searching…' : 'Search'}
              </button>
            </div>
            <p className="pull-hint muted">
              {dlStatus ?? 'Pick a model, choose a quant (Q4_K_M is the recommended balance), and download — no URL needed. Vision models pair a projector automatically.'}
            </p>
            {hfError && <p className="search-note muted">{hfError}</p>}

            {hfResults && hfResults.length > 0 && (
              <div className="search-results">
                {hfResults.map((r) => {
                  const files = hfFiles[r.repo]
                  const projectors = files?.filter((f) => f.is_mmproj) ?? []
                  return (
                    <div key={r.repo} className="hf-repo">
                      <div className="search-row">
                        <div>
                          <span className="sr-name">{r.label}</span> <code className="sr-id">{r.repo}</code>
                          {r.publisher === 'official' && <span className="prov-badge official" title={`Published by ${r.owner} — the model's own org (first-party)`}>official</span>}
                          {r.publisher === 'trusted' && <span className="prov-badge trusted" title={`${r.owner} — a well-known community GGUF publisher`}>trusted</span>}
                          {r.gated && <span className="cloud-badge" title="Gated/private repo — needs Hugging Face auth to download">gated</span>}
                          <div className="sr-desc muted">↓ {r.downloads.toLocaleString()} · ♥ {r.likes.toLocaleString()}</div>
                        </div>
                        <button className="ghost" onClick={() => toggleHfRepo(r.repo)}>
                          {hfOpen === r.repo ? 'Hide files' : 'Show GGUF files'}
                        </button>
                      </div>

                      {hfOpen === r.repo && (
                        <div className="hf-files">
                          {!files && <p className="search-note muted">Loading files…</p>}
                          {files && files.length === 0 && <p className="search-note muted">No .gguf files in this repo.</p>}

                          {projectors.length > 0 && (
                            <label className="hf-proj">
                              Vision projector (pairs with the model):{' '}
                              <select value={hfProj[r.repo] ?? ''} onChange={(e) => setHfProj((m) => ({ ...m, [r.repo]: e.target.value }))}>
                                <option value="">none</option>
                                {projectors.map((p) => <option key={p.url} value={p.url}>{p.filename} ({p.size_gb}GB)</option>)}
                              </select>
                            </label>
                          )}

                          {files?.filter((f) => !f.is_mmproj).map((f) => (
                            <div key={f.url} className="hf-file-row">
                              <div>
                                <code className="sr-id">{f.quant ?? 'GGUF'}</code> · {f.size_gb}GB
                                {f.recommended && <span className="cloud-badge" title="Best size/quality balance for most machines">recommended</span>}
                                <div className="sr-desc muted">{f.filename}</div>
                              </div>
                              <button
                                onClick={() => downloadHfFile(r.repo, f)}
                                disabled={downloading}
                                title={`Saves as ${suggestName(r.repo, f)}`}
                              >
                                {downloading && dlActive === f.url ? 'Downloading…' : 'Download'}
                              </button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
            {hfResults && hfResults.length === 0 && !hfError && <p className="search-note muted">No GGUF repos found.</p>}

            <button className="link-btn" onClick={() => setShowRawUrl((v) => !v)}>
              {showRawUrl ? 'Hide direct-URL option' : 'Advanced: paste a direct .gguf URL'}
            </button>
            {showRawUrl && (
              <div className="import-row">
                <input value={dlName} placeholder="Name it, or pick an existing model" list="lib-model-names"
                  onChange={(e) => setDlName(e.target.value)} />
                <input value={dlUrl} placeholder="GGUF URL (e.g. https://huggingface.co/…/model.Q4_K_M.gguf)"
                  onChange={(e) => setDlUrl(e.target.value)} />
                <input value={dlProjUrl} placeholder="Vision projector mmproj .gguf URL (optional)"
                  onChange={(e) => setDlProjUrl(e.target.value)} />
                <button onClick={runDownload} disabled={downloading || !dlName.trim() || !dlUrl.trim()}>
                  {downloading ? 'Downloading…' : 'Download'}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      <div className="filters">
        <button className={`chip ${!purpose ? 'on' : ''}`} onClick={() => setPurpose(null)}>All purposes</button>
        {lib.tags.map((t) => (
          <button key={t} className={`chip ${purpose === t ? 'on' : ''}`} onClick={() => setPurpose(t)}>{t}</button>
        ))}
        <select className="family-filter" value={family ?? ''} onChange={(e) => setFamily(e.target.value || null)}>
          <option value="">All families</option>
          {lib.families.map((f) => <option key={f} value={f}>{f}</option>)}
        </select>
        <span className="muted filter-count">{filtered.length} of {lib.models.length}</span>
      </div>

      {notice && (
        <div className={`pull-notice ${notice.kind}`}>
          <span>{notice.text}</span>
          <button onClick={() => { setNotice(null); downloads.clearResult() }} aria-label="Dismiss">×</button>
        </div>
      )}

      <div className="model-grid">
        {filtered.map((m) => (
          <ModelCard
            key={m.name} m={m}
            active={dl.active[m.name]} paused={dl.paused[m.name]}
            onDownload={() => downloads.start(m.name)} onPause={() => downloads.pause(m.name)} onCancel={() => downloads.cancel(m.name)}
            onUninstall={() => uninstall(m.name)} onForget={() => forget(m.name)}
          />
        ))}
      </div>
      {filtered.length === 0 && <p className="muted">No models match this filter.</p>}

      {lib.extra_installed.length > 0 && (
        <>
          <h2 className="extra-head">Installed but not in your list</h2>
          <div className="model-grid">
            {lib.extra_installed.map((m) => (
              <div key={m.name} className="model-card">
                <div className="mc-top"><span className="mc-title">{m.name}</span></div>
                <div className="mc-desc muted">Pulled outside the app.</div>
                <div className="mc-foot">
                  <span className="mc-size">{m.installed_size_gb}GB on disk</span>
                  <div className="mc-actions">
                    <button onClick={() => addByName(m.name)}>Add to list</button>
                    <button className="danger" onClick={() => uninstall(m.name)}>Uninstall</button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </>
      )}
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
    <div className={`model-card ${m.installed ? 'installed' : ''}`}>
      <div className="mc-top">
        <span className="mc-title">{m.label}</span>
        <div className="mc-top-right">
          <span className={`fit-badge fit-${m.fit}`}>{FIT_LABEL[m.fit]}</span>
          <button className="forget-x" title="Remove from list" onClick={onForget} aria-label="Remove from list">×</button>
        </div>
      </div>
      <div className="mc-tags">
        {m.tags.map((t) => <span key={t} className="tag">{t}</span>)}
        {m.family && <span className="tag ghost">{m.family}</span>}
      </div>
      <div className="mc-desc">{m.description || <span className="muted">No description — fills in after download.</span>}</div>

      {isPulling ? (
        <div className="mc-progress">
          <div className="bar"><div className="bar-fill" style={{ width: `${progress! < 0 ? 8 : progress}%` }} /></div>
          <div className="mc-progress-foot">
            <span className="mc-status muted">{status}{progress! >= 0 ? ` · ${progress}%` : ''}</span>
            <div className="mc-actions">
              <button className="mini" onClick={onPause}>Pause</button>
              <button className="mini danger" onClick={onCancel}>Cancel</button>
            </div>
          </div>
        </div>
      ) : isPaused ? (
        <div className="mc-progress">
          <div className="bar paused"><div className="bar-fill" style={{ width: `${paused!.percent < 0 ? 8 : paused!.percent}%` }} /></div>
          <div className="mc-progress-foot">
            <span className="mc-status muted">paused{paused!.percent >= 0 ? ` at ${paused!.percent}%` : ''}</span>
            <div className="mc-actions">
              <button className="mini primary" onClick={onDownload}>Resume</button>
              <button className="mini danger" onClick={onCancel}>Cancel</button>
            </div>
          </div>
        </div>
      ) : (
        <div className="mc-foot">
          <span className="mc-size">
            {m.installed
              ? `${m.installed_size_gb ?? m.size_gb ?? '?'}GB on disk`
              : `${m.size_gb ? `${m.size_gb}GB` : 'size unknown'}${m.min_ram_gb ? ` · needs ${m.min_ram_gb}GB` : ''}`}
          </span>
          {m.installed ? (
            <button className="danger" onClick={onUninstall}>Uninstall</button>
          ) : (
            <button className="primary" disabled={m.fit === 'over'} onClick={onDownload}>Download</button>
          )}
        </div>
      )}
    </div>
  )
}
