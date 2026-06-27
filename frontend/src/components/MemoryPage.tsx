import { useEffect, useMemo, useState } from 'react'
import { Brain, Check, Download, Pencil, Pin, Search, Trash2, X } from 'lucide-react'
import { api } from '../api'
import type { MemoryNote, MemoryProposal, Model } from '../types'
import { ModelSelector } from './ModelSelector'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { Badge } from '@/components/ui/badge'

function tagList(value: string): string[] {
  return value.split(',').map((tag) => tag.trim()).filter(Boolean)
}

export function MemoryPage() {
  const [notes, setNotes] = useState<MemoryNote[]>([])
  const [proposals, setProposals] = useState<MemoryProposal[]>([])
  const [models, setModels] = useState<Model[]>([])
  const [query, setQuery] = useState('')
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [tags, setTags] = useState('')
  const [editing, setEditing] = useState<MemoryNote | null>(null)
  const [proposalText, setProposalText] = useState('')
  const [proposalMode, setProposalMode] = useState<'explicit' | 'assisted'>('explicit')
  const [proposalModel, setProposalModel] = useState('')
  const [proposalTags, setProposalTags] = useState('')
  const [busy, setBusy] = useState(false)

  async function refresh() {
    const [nextNotes, nextProposals] = await Promise.all([api.memoryNotes(), api.memoryProposals()])
    setNotes(nextNotes)
    setProposals(nextProposals)
  }

  useEffect(() => { void refresh() }, [])
  useEffect(() => {
    api.models().then(setModels).catch(() => setModels([]))
  }, [])

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return notes
    return notes.filter((note) => (
      note.title.toLowerCase().includes(q)
      || note.body.toLowerCase().includes(q)
      || note.tags.some((tag) => tag.includes(q))
    ))
  }, [notes, query])

  function resetEditor() {
    setEditing(null)
    setTitle('')
    setBody('')
    setTags('')
  }

  function editNote(note: MemoryNote) {
    setEditing(note)
    setTitle(note.title)
    setBody(note.body)
    setTags(note.tags.join(', '))
  }

  async function saveNote() {
    if (!title.trim() || !body.trim()) return
    setBusy(true)
    try {
      if (editing) {
        await api.updateMemoryNote(editing.id, {
          ...editing,
          title: title.trim(),
          body: body.trim(),
          tags: tagList(tags),
        })
      } else {
        await api.createMemoryNote({ title: title.trim(), body: body.trim(), tags: tagList(tags) })
      }
      resetEditor()
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  async function togglePin(note: MemoryNote) {
    await api.updateMemoryNote(note.id, { ...note, pinned: !note.pinned })
    await refresh()
  }

  function exportNotes() {
    const lines = ['# AI Directive Memory Export', '', `Exported: ${new Date().toISOString()}`, '']
    for (const note of visible) {
      lines.push(`## ${note.title}`, '')
      lines.push(`- id: ${note.id}`)
      lines.push(`- scope: ${note.scope}${note.project_path ? ` (${note.project_path})` : ''}`)
      lines.push(`- tags: ${note.tags.join(', ') || 'none'}`)
      lines.push(`- pinned: ${note.pinned ? 'yes' : 'no'}`)
      lines.push('', note.body, '')
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `ai-directive-memory-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.md`
    a.click()
    URL.revokeObjectURL(url)
  }

  async function removeNote(id: string) {
    if (!confirm('Delete this memory note?')) return
    await api.deleteMemoryNote(id)
    await refresh()
  }

  async function applyProposal(id: number) {
    await api.applyMemoryProposal(id)
    await refresh()
  }

  async function rejectProposal(id: number) {
    await api.rejectMemoryProposal(id)
    await refresh()
  }

  async function proposeMemory() {
    if (!proposalText.trim()) return
    if (proposalMode === 'assisted' && !proposalModel) return
    setBusy(true)
    try {
      await api.createMemoryProposals({
        text: proposalText.trim(),
        tags: tagList(proposalTags),
        source: 'memory-page',
        mode: proposalMode,
        model_id: proposalMode === 'assisted' ? proposalModel : undefined,
      })
      setProposalText('')
      setProposalTags('')
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="flex min-w-0 flex-1 flex-col overflow-y-auto p-6">
      <header className="mb-5">
        <div className="flex items-center gap-2">
          <Brain className="size-5 text-primary" />
          <h1 className="text-2xl font-semibold tracking-tight">Memory</h1>
          <Badge variant="secondary">{notes.length} notes</Badge>
          <Button variant="outline" size="sm" className="ml-auto gap-1.5" onClick={exportNotes} disabled={!visible.length}>
            <Download className="size-3.5" />
            Export
          </Button>
        </div>
        <p className="mt-1 text-sm text-muted-foreground">
          Second Mind notes are local Markdown files. Chat uses them only when Memory is enabled.
        </p>
      </header>

      <div className="grid min-h-0 gap-4 xl:grid-cols-[420px_1fr]">
        <section className="space-y-4">
          <div className="rounded-lg border border-border bg-card p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">
                {editing ? 'Edit note' : 'Add note'}
              </h2>
              {editing && (
                <Button size="sm" variant="ghost" onClick={resetEditor}>
                  <X className="size-3.5" />
                  Cancel
                </Button>
              )}
            </div>
            <div className="space-y-2">
              <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Title" />
              <Input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="tags, comma separated" />
              <Textarea value={body} onChange={(e) => setBody(e.target.value)} placeholder="Memory body" className="min-h-36" />
              <Button onClick={saveNote} disabled={busy || !title.trim() || !body.trim()} className="w-full">
                {editing ? 'Save changes' : 'Save memory'}
              </Button>
            </div>
          </div>

          <div className="rounded-lg border border-border bg-card p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">Review queue</h2>
              <Badge variant="outline">{proposals.length}</Badge>
            </div>
            <div className="mb-4 space-y-2 rounded-md border border-border bg-secondary/20 p-3">
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant={proposalMode === 'explicit' ? 'default' : 'outline'} onClick={() => setProposalMode('explicit')}>
                  Explicit
                </Button>
                <Button size="sm" variant={proposalMode === 'assisted' ? 'default' : 'outline'} onClick={() => setProposalMode('assisted')}>
                  Assisted
                </Button>
              </div>
              {proposalMode === 'assisted' && (
                <ModelSelector
                  value={proposalModel}
                  onChange={setProposalModel}
                  models={models}
                  placeholder="Extraction model"
                  className="w-full"
                />
              )}
              <Textarea
                value={proposalText}
                onChange={(e) => setProposalText(e.target.value)}
                placeholder={proposalMode === 'explicit' ? 'remember: preference or durable fact' : 'Paste completed turn or run text'}
                className="min-h-24"
              />
              <Input value={proposalTags} onChange={(e) => setProposalTags(e.target.value)} placeholder="proposal tags, comma separated" />
              <Button
                size="sm"
                onClick={() => void proposeMemory()}
                disabled={busy || !proposalText.trim() || (proposalMode === 'assisted' && !proposalModel)}
                className="w-full"
              >
                Propose memories
              </Button>
            </div>
            {proposals.length === 0 ? (
              <p className="text-sm text-muted-foreground">No pending memory proposals.</p>
            ) : (
              <div className="space-y-2">
                {proposals.map((proposal) => {
                  const payload = proposal.payload as { title?: string; body?: string; tags?: string[] }
                  return (
                    <div key={proposal.id} className="rounded-md border border-border bg-secondary/20 p-3">
                      <div className="flex items-center gap-2">
                        <div className="font-medium">{payload.title || 'Untitled memory'}</div>
                        <Badge variant="outline" className="capitalize">{proposal.operation}</Badge>
                      </div>
                      <p className="mt-1 line-clamp-3 text-sm text-muted-foreground">{payload.body}</p>
                      <div className="mt-3 flex items-center justify-end gap-2">
                        <Button size="sm" variant="outline" onClick={() => rejectProposal(proposal.id)}>
                          <X className="size-3.5" />
                          Reject
                        </Button>
                        <Button size="sm" onClick={() => applyProposal(proposal.id)}>
                          <Check className="size-3.5" />
                          Apply
                        </Button>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </section>

        <section className="min-w-0 rounded-lg border border-border bg-card">
          <div className="flex items-center gap-2 border-b border-border p-3">
            <Search className="size-4 text-muted-foreground" />
            <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search memory" className="border-0 bg-transparent shadow-none focus-visible:ring-0" />
          </div>
          <div className="max-h-[calc(100vh-190px)] space-y-2 overflow-y-auto p-3">
            {visible.length === 0 ? (
              <div className="rounded-md border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
                No matching memory notes.
              </div>
            ) : visible.map((note) => (
              <article key={note.id} className="rounded-md border border-border bg-background p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex min-w-0 items-center gap-2">
                      <h2 className="truncate font-semibold">{note.title}</h2>
                      {note.pinned && <Pin className="size-3.5 shrink-0 fill-primary text-primary" />}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      <Badge variant="outline">{note.scope === 'project' ? 'project' : 'app'}</Badge>
                      {note.tags.map((tag) => <Badge key={tag} variant="secondary">{tag}</Badge>)}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button size="icon" variant="ghost" className="text-muted-foreground hover:text-foreground" onClick={() => togglePin(note)} aria-label={`${note.pinned ? 'Unpin' : 'Pin'} ${note.title}`}>
                      <Pin className={`size-4 ${note.pinned ? 'fill-primary text-primary' : ''}`} />
                    </Button>
                    <Button size="icon" variant="ghost" className="text-muted-foreground hover:text-foreground" onClick={() => editNote(note)} aria-label={`Edit ${note.title}`}>
                      <Pencil className="size-4" />
                    </Button>
                    <Button size="icon" variant="ghost" className="text-muted-foreground hover:text-destructive" onClick={() => removeNote(note.id)} aria-label={`Delete ${note.title}`}>
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                </div>
                <p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-muted-foreground">{note.body}</p>
                <div className="mt-3 truncate font-mono text-[11px] text-muted-foreground">
                  {note.project_path ? `${note.project_path} · ` : ''}{note.path}
                </div>
              </article>
            ))}
          </div>
        </section>
      </div>
    </main>
  )
}
