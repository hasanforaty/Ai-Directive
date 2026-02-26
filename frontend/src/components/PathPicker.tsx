import { useEffect, useState } from 'react'
import { ArrowUp, File, Folder } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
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
    <Dialog open onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title || (mode === 'dir' ? 'Choose a folder' : 'Choose a file')}</DialogTitle>
        </DialogHeader>

        <div className="flex items-center gap-2">
          <Select value="" onValueChange={(v) => v && open(v)}>
            <SelectTrigger className="h-8 w-[140px] shrink-0"><SelectValue placeholder="jump to…" /></SelectTrigger>
            <SelectContent>
              {roots.map((r) => <SelectItem key={r.path} value={r.path}>{r.label}</SelectItem>)}
            </SelectContent>
          </Select>
          <Button variant="secondary" size="sm" className="shrink-0 gap-1" disabled={!parent} onClick={() => parent && open(parent)}>
            <ArrowUp className="size-3.5" /> Up
          </Button>
          <code className="min-w-0 flex-1 truncate rounded bg-secondary px-2 py-1.5 text-xs text-muted-foreground" title={cwd}>{cwd || '—'}</code>
        </div>

        {error && <p className="text-sm text-red-400">{error}</p>}

        <ScrollArea className="h-80 rounded-lg border border-border bg-secondary/40">
          {loading && <div className="p-4 text-center text-sm text-muted-foreground">loading…</div>}
          {!loading && entries.length === 0 && <div className="p-4 text-center text-sm text-muted-foreground">empty folder</div>}
          {!loading && entries.map((e) => (
            <div
              key={e.path}
              className={cn(
                'flex cursor-pointer items-center gap-2.5 border-b border-border px-3 py-1.5 text-sm transition-colors hover:bg-accent',
                selected === e.path && 'bg-primary/15',
              )}
              onClick={() => choose(e)}
              onDoubleClick={() => { if (e.is_dir) open(e.path); else { onPick(e.path); onClose() } }}
            >
              {e.is_dir ? <Folder className="size-4 shrink-0 text-primary" /> : <File className="size-4 shrink-0 text-muted-foreground" />}
              <span className={cn('min-w-0 flex-1 truncate', e.is_dir && 'font-medium')}>{e.name}</span>
              <span className="shrink-0 text-xs text-muted-foreground">{human(e.size)}</span>
            </div>
          ))}
        </ScrollArea>

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button disabled={!result} onClick={confirm}>
            {mode === 'dir' ? `Use ${selected ? 'folder' : 'this folder'}` : 'Choose file'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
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
    <div className="flex flex-1 gap-2">
      <Input value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} className="h-9 flex-1" />
      <Button type="button" variant="secondary" className="shrink-0" onClick={() => setOpen(true)}>Browse…</Button>
      {open && (
        <PathPicker mode={mode} ext={ext} title={title}
          onPick={onChange} onClose={() => setOpen(false)} />
      )}
    </div>
  )
}
