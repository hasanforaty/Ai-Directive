import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Library, LibraryModel } from '../types'

const FIT_LABEL: Record<string, string> = { ok: 'fits well', tight: 'tight', over: "won't fit" }

interface Props {
  // Called after an install/remove so the chat model pickers refresh too.
  onChanged: () => void
}

export function ModelsPage({ onChanged }: Props) {
  const [lib, setLib] = useState<Library | null>(null)
  // name -> progress percent (0-100) or -1 for indeterminate while pulling
  const [pulling, setPulling] = useState<Record<string, number>>({})
  const [pullStatus, setPullStatus] = useState<Record<string, string>>({})
  const [custom, setCustom] = useState('')
  const [notice, setNotice] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)

  async function load() { setLib(await api.library()) }
  useEffect(() => { void load() }, [])

  async function install(name: string) {
    setNotice(null)
    setPulling((p) => ({ ...p, [name]: -1 }))
    setPullStatus((s) => ({ ...s, [name]: 'starting…' }))
    let errored = false
    try {
      await api.streamPull(name, (ev) => {
        if (ev.type === 'progress') {
          setPullStatus((s) => ({ ...s, [name]: ev.status ?? '' }))
          if (ev.total && ev.completed != null) {
            setPulling((p) => ({ ...p, [name]: Math.round((ev.completed! / ev.total!) * 100) }))
          }
        } else if (ev.type === 'error') {
          errored = true
          setNotice({ kind: 'error', text: ev.text ?? 'Pull failed.' })
        }
      })
    } catch (e) {
      errored = true
      setNotice({ kind: 'error', text: (e as Error).message })
    } finally {
      setPulling((p) => { const n = { ...p }; delete n[name]; return n })
      setPullStatus((s) => { const n = { ...s }; delete n[name]; return n })
      if (!errored) setNotice({ kind: 'success', text: `Installed ${name}.` })
      await load()
      onChanged()
    }
  }

  async function remove(name: string) {
    if (!confirm(`Remove ${name}? This frees its disk space.`)) return
    await api.removeModel(name)
    await load()
    onChanged()
  }

  function installCustom() {
    const name = custom.trim()
    if (name) { setCustom(''); void install(name) }
  }

  if (!lib) return <div className="models-page"><p className="muted">Loading library…</p></div>

  const catalogNames = new Set(lib.models.map((m) => m.name))

  return (
    <div className="models-page">
      <div className="models-head">
        <div>
          <h1>Models</h1>
          <p className="muted">
            Install local models on demand. Your machine: <b>{lib.host_ram_gb}GB RAM</b>
            {!lib.ollama_reachable && <span className="bad"> · Ollama not reachable — start it to install</span>}
          </p>
        </div>
        <div className="custom-pull-wrap">
          <div className="custom-pull">
            <input
              value={custom}
              placeholder="Pull any model by exact name, e.g. qwen3:8b"
              onChange={(e) => setCustom(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && installCustom()}
            />
            <button onClick={installCustom} disabled={!custom.trim()}>Pull</button>
          </div>
          <p className="pull-hint muted">
            Exact lowercase names from <a href="https://ollama.com/library" target="_blank" rel="noreferrer">ollama.com/library</a>
            {' '}— e.g. <code>llama3.3</code>, <code>deepseek-r1:7b</code>. Spaces/versions like "GLM 5.1" won't match.
          </p>
        </div>
      </div>

      {notice && (
        <div className={`pull-notice ${notice.kind}`}>
          <span>{notice.text}</span>
          <button onClick={() => setNotice(null)} aria-label="Dismiss">×</button>
        </div>
      )}

      {Object.keys(pulling).filter((n) => !catalogNames.has(n)).map((name) => (
        <div key={name} className="custom-active">
          <div className="ca-head">
            Pulling <b>{name}</b> · {pullStatus[name] ?? ''}{(pulling[name] ?? -1) >= 0 ? ` · ${pulling[name]}%` : ''}
          </div>
          <div className="bar"><div className="bar-fill" style={{ width: `${(pulling[name] ?? -1) < 0 ? 8 : pulling[name]}%` }} /></div>
        </div>
      ))}

      <div className="model-grid">
        {lib.models.map((m) => (
          <ModelCard
            key={m.name}
            m={m}
            progress={pulling[m.name]}
            status={pullStatus[m.name]}
            onInstall={() => install(m.name)}
            onRemove={() => remove(m.name)}
          />
        ))}
      </div>

      {lib.extra_installed.length > 0 && (
        <>
          <h2 className="extra-head">Other installed models</h2>
          <div className="model-grid">
            {lib.extra_installed.map((m) => (
              <div key={m.name} className="model-card">
                <div className="mc-top"><span className="mc-title">{m.name}</span></div>
                <div className="mc-desc muted">Not in the curated list.</div>
                <div className="mc-foot">
                  <span className="mc-size">{m.installed_size_gb}GB on disk</span>
                  <button className="danger" onClick={() => remove(m.name)}>Remove</button>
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
  m, progress, status, onInstall, onRemove,
}: {
  m: LibraryModel
  progress: number | undefined
  status: string | undefined
  onInstall: () => void
  onRemove: () => void
}) {
  const isPulling = progress !== undefined
  return (
    <div className={`model-card ${m.installed ? 'installed' : ''}`}>
      <div className="mc-top">
        <span className="mc-title">{m.label}</span>
        <span className={`fit-badge fit-${m.fit}`}>{FIT_LABEL[m.fit]}</span>
      </div>
      <div className="mc-tags">
        {m.tags.map((t) => <span key={t} className="tag">{t}</span>)}
        <span className="tag ghost">{m.family}</span>
      </div>
      <div className="mc-desc">{m.description}</div>

      {isPulling ? (
        <div className="mc-progress">
          <div className="bar"><div className="bar-fill" style={{ width: `${progress! < 0 ? 8 : progress}%` }} /></div>
          <span className="mc-status muted">{status}{progress! >= 0 ? ` · ${progress}%` : ''}</span>
        </div>
      ) : (
        <div className="mc-foot">
          <span className="mc-size">
            {m.installed ? `${m.installed_size_gb ?? m.size_gb}GB on disk` : `${m.size_gb}GB · needs ${m.min_ram_gb}GB`}
          </span>
          {m.installed ? (
            <button className="danger" onClick={onRemove}>Remove</button>
          ) : (
            <button className="primary" disabled={m.fit === 'over'} onClick={onInstall}>
              Install
            </button>
          )}
        </div>
      )}
    </div>
  )
}
