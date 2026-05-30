import { useEffect, useMemo, useState } from 'react'
import { Brain, Check, Search, Trash2, X } from 'lucide-react'
import { api } from '../api'
import type { MemoryNote, MemoryProposal } from '../types'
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
  const [query, setQuery] = useState('')
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [tags, setTags] = useState('')
  const [busy, setBusy] = useState(false)

  async function refresh() {
    const [nextNotes, nextProposals] = await Promise.all([api.memoryNotes(), api.memoryProposals()])
    setNotes(nextNotes)
    setProposals(nextProposals)
  }

  useEffect(() => { void refresh() }, [])

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return notes
    return notes.filter((note) => (
      note.title.toLowerCase().includes(q)
      || note.body.toLowerCase().includes(q)
      || note.tags.some((tag) => tag.includes(q))
    ))
  }, [notes, query])

  async function saveNote() {
    if (!title.trim() || !body.trim()) return
    setBusy(true)
    try {
      await api.createMemoryNote({ title: title.trim(), body: body.trim(), tags: tagList(tags) })
      setTitle('')
      setBody('')
      setTags('')
      await refresh()
    } finally {
      setBusy(false)
    }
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

  return (
    <main className="flex min-w-0 flex-1 flex-col overflow-y-auto p-6">
      <header className="mb-5">
        <div className="flex items-center gap-2">
          <Brain className="size-5 text-primary" />
          <h1 className="text-2xl font-semibold tracking-tight">Memory</h1>
          <Badge variant="secondary">{notes.length} notes</Badge>
        </div>
        <p className="mt-1 text-sm text-muted-foreground">
          Second Mind notes are local Markdown files. Chat uses them only when Memory is enabled.
        </p>
      </header>

      <div className="grid min-h-0 gap-4 xl:grid-cols-[420px_1fr]">
        <section className="space-y-4">
          <div className="rounded-lg border border-border bg-card p-4">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted-foreground">Add note</h2>
            <div className="space-y-2">
              <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Title" />
              <Input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="tags, comma separated" />
              <Textarea value={body} onChange={(e) => setBody(e.target.value)} placeholder="Memory body" className="min-h-36" />
              <Button onClick={saveNote} disabled={busy || !title.trim() || !body.trim()} className="w-full">
                Save memory
              </Button>
            </div>
          </div>

          <div className="rounded-lg border border-border bg-card p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">Review queue</h2>
              <Badge variant="outline">{proposals.length}</Badge>
            </div>
            {proposals.length === 0 ? (
              <p className="text-sm text-muted-foreground">No pending memory proposals.</p>
            ) : (
              <div className="space-y-2">
                {proposals.map((proposal) => {
                  const payload = proposal.payload as { title?: string; body?: string; tags?: string[] }
                  return (
                    <div key={proposal.id} className="rounded-md border border-border bg-secondary/20 p-3">
                      <div className="font-medium">{payload.title || 'Untitled memory'}</div>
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
                    <h2 className="truncate font-semibold">{note.title}</h2>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {note.tags.map((tag) => <Badge key={tag} variant="secondary">{tag}</Badge>)}
                    </div>
                  </div>
                  <Button size="icon" variant="ghost" className="shrink-0 text-muted-foreground hover:text-destructive" onClick={() => removeNote(note.id)} aria-label={`Delete ${note.title}`}>
                    <Trash2 className="size-4" />
                  </Button>
                </div>
                <p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-muted-foreground">{note.body}</p>
                <div className="mt-3 truncate font-mono text-[11px] text-muted-foreground">{note.path}</div>
              </article>
            ))}
          </div>
        </section>
      </div>
    </main>
  )
}
