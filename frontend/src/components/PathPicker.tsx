import { useEffect, useState } from 'react'
import { api } from '../api'
import type { FsEntry, FsRoot } from '../types'

// A server-side filesystem browser: the backend lists directories (confined to
// configured roots), so this picks REAL paths the backend can open — which is
// what every path field in the app feeds into. `mode` decides whether a file or
// a folder is the result; `ext` filters which files are shown in file mode.

function human(size: number | null): string {
  if (size == null) return ''
  const u = ['B', 'KB', 'MB', 'GB']
  let n = size, i = 0
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++ }
  return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${u[i]}`
}

export function PathPicker({ mode, ext, title, onPick, onClose }: {
  mode: 'file' | 'dir'
  ext?: string[]
  title?: string
  onPick: (path: string) => void
  onClose: () => void
}) {
  const [roots, setRoots] = useState<FsRoot[]>([])
  const [cwd, setCwd] = useState('')
  const [parent, setParent] = useState<string | null>(null)
  const [entries, setEntries] = useState<FsEntry[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  async function open(path: string) {
    setLoading(true); setError(null); setSelected(null)
    try {
      const d = await api.fsList(path, { dirsOnly: mode === 'dir', ext })
      setCwd(d.path); setParent(d.parent); setEntries(d.entries)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    api.fsRoots().then((r) => {
      setRoots(r)
      if (r.length) open(r[0].path)
    }).catch((e) => setError((e as Error).message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const choose = (e: FsEntry) => {
    if (e.is_dir) {
      if (mode === 'dir') setSelected(e.path === selected ? null : e.path)
      else open(e.path)
    } else {
      setSelected(e.path === selected ? null : e.path)
    }
  }

  // In folder mode the result is the selected sub-folder, else the current dir.
  const result = mode === 'dir' ? (selected ?? cwd) : selected
  const confirm = () => { if (result) { onPick(result); onClose() } }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal fs-modal" onClick={(e) => e.stopPropagation()}>
        <h2>{title || (mode === 'dir' ? 'Choose a folder' : 'Choose a file')}</h2>

        <div className="fs-bar">
          <select value="" onChange={(e) => { if (e.target.value) open(e.target.value) }}>
            <option value="">jump to…</option>
            {roots.map((r) => <option key={r.path} value={r.path}>{r.label}</option>)}
          </select>
          <button className="ghost" disabled={!parent} onClick={() => parent && open(parent)}>↑ Up</button>
          <code className="fs-cwd" title={cwd}>{cwd || '—'}</code>
        </div>

        {error && <p className="fs-error">{error}</p>}

        <div className="fs-list">
          {loading && <div className="fs-empty muted">loading…</div>}
          {!loading && entries.length === 0 && <div className="fs-empty muted">empty folder</div>}
          {!loading && entries.map((e) => (
            <div
              key={e.path}
              className={`fs-row ${e.is_dir ? 'dir' : 'file'} ${selected === e.path ? 'sel' : ''}`}
              onClick={() => choose(e)}
              onDoubleClick={() => { if (e.is_dir) open(e.path); else { onPick(e.path); onClose() } }}
            >
              <span className="fs-icon">{e.is_dir ? '📁' : '📄'}</span>
              <span className="fs-name">{e.name}</span>
              <span className="fs-size muted">{human(e.size)}</span>
            </div>
          ))}
        </div>

        <div className="modal-actions">
          <button className="ghost" onClick={onClose}>Cancel</button>
          <button disabled={!result} onClick={confirm}>
            {mode === 'dir' ? `Use ${selected ? 'folder' : 'this folder'}` : 'Choose file'}
          </button>
        </div>
      </div>
    </div>
  )
}

// Text input + a "Browse…" button that opens the picker. The text field stays
// editable so paths can still be pasted/typed (and new output names entered).
export function PathField({ value, onChange, mode = 'file', ext, placeholder, title }: {
  value: string
  onChange: (path: string) => void
  mode?: 'file' | 'dir'
  ext?: string[]
  placeholder?: string
  title?: string
}) {
  const [open, setOpen] = useState(false)
  return (
    <div className="path-field">
      <input value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      <button type="button" className="ghost" onClick={() => setOpen(true)}>Browse…</button>
      {open && (
        <PathPicker mode={mode} ext={ext} title={title}
          onPick={onChange} onClose={() => setOpen(false)} />
      )}
    </div>
  )
}
