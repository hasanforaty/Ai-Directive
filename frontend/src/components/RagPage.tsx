import { useEffect, useState } from 'react'
import { BookOpen, FileText, Link2, Loader2, Paperclip, Plus, Search, Tags, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { RagDocument, RagHit } from '../types'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'

function parseTags(value: string): string[] {
  const seen = new Set<string>()
  return value.split(',').map((tag) => tag.trim().toLowerCase()).filter((tag) => {
    if (!tag || seen.has(tag)) return false
    seen.add(tag)
    return true
  })
}

function formatScore(value?: number) {
  return typeof value === 'number' ? value.toFixed(3) : 'n/a'
}

/**
 * Knowledge page — ingest documents (text or URL) into RAG and test retrieval.
 * Consumes the /api/rag/* endpoints; retrieved passages show their source so the
 * citation trail is visible. Agents can use the same corpus via the rag_search tool.
 */
export function RagPage({ onChanged }: { onChanged?: () => void }) {
  const [docs, setDocs] = useState<RagDocument[]>([])
  const [mode, setMode] = useState<'text' | 'url' | 'file'>('text')
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [url, setUrl] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [preferMarkitdown, setPreferMarkitdown] = useState(false)
  const [tagInput, setTagInput] = useState('')
  const [ingesting, setIngesting] = useState(false)

  const [query, setQuery] = useState('')
  const [searchTagInput, setSearchTagInput] = useState('')
  const [hits, setHits] = useState<RagHit[] | null>(null)
  const [searching, setSearching] = useState(false)
  const [staleDocs, setStaleDocs] = useState(0)
  const [embedModel, setEmbedModel] = useState('')
  const [rerankModel, setRerankModel] = useState('')
  const [contextModel, setContextModel] = useState('')
  const [savingModels, setSavingModels] = useState(false)
  const [reindexing, setReindexing] = useState(false)
  const canIngest = mode === 'text' ? !!text.trim() : mode === 'url' ? !!url.trim() : !!file
  const canSearch = !!query.trim()

  async function refresh() {
    try {
      const r = await api.ragDocuments()
      setDocs(r.documents)
      setStaleDocs(r.stale_documents ?? 0)
    } catch (e) { toast.error((e as Error).message) }
  }
  useEffect(() => {
    void refresh()
    void api.settings().then((s) => {
      setEmbedModel(s.rag_embed_model ?? '')
      setRerankModel(s.rag_rerank_model ?? '')
      setContextModel(s.rag_context_model ?? '')
    }).catch(() => {})
  }, [])

  async function saveModels() {
    setSavingModels(true)
    try {
      const s = await api.updateRagSettings({
        rag_embed_model: embedModel.trim(),
        rag_rerank_model: rerankModel.trim(),
        rag_context_model: contextModel.trim(),
      })
      setEmbedModel(s.rag_embed_model ?? '')
      setRerankModel(s.rag_rerank_model ?? '')
      setContextModel(s.rag_context_model ?? '')
      toast.success('Retrieval settings saved')
      await refresh()  // embed-model change may mark documents stale
    } catch (e) { toast.error((e as Error).message) }
    finally { setSavingModels(false) }
  }

  async function reindex() {
    setReindexing(true)
    try {
      const r = await api.ragReindex()
      toast.success(`Re-embedded ${r.reindexed} document${r.reindexed === 1 ? '' : 's'} (${r.scheme})`)
      await refresh()
    } catch (e) { toast.error((e as Error).message) }
    finally { setReindexing(false) }
  }

  async function ingest() {
    if (mode === 'file' && !file) return
    const tags = parseTags(tagInput)
    const converter: 'built-in' | 'markitdown' = preferMarkitdown ? 'markitdown' : 'built-in'
    const body = mode === 'url' ? { url: url.trim(), title: title.trim() || undefined, tags, converter }
                                : { text: text.trim(), title: title.trim() || undefined, tags }
    if ((mode === 'url' && !body.url) || (mode === 'text' && !body.text)) return
    setIngesting(true)
    try {
      const r = mode === 'file'
        ? await api.ragIngestFile(file as File, title.trim() || undefined, tags, preferMarkitdown ? 'markitdown' : 'built-in')
        : await api.ragIngest(body)
      toast.success(`Ingested “${r.title}” — ${r.chunks} chunk${r.chunks === 1 ? '' : 's'}${r.converter ? ` · ${r.converter}` : ''}`, {
        description: r.conversion_warning,
      })
      setText(''); setUrl(''); setTitle(''); setTagInput(''); setFile(null); setPreferMarkitdown(false)
      await refresh()
      onChanged?.()
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setIngesting(false)
    }
  }

  async function runSearch() {
    if (!query.trim()) return
    setSearching(true)
    try { setHits(await api.ragSearch(query.trim(), undefined, parseTags(searchTagInput))) }
    catch (e) { toast.error((e as Error).message) }
    finally { setSearching(false) }
  }

  async function remove(id: number) {
    try { await api.ragDelete(id); await refresh(); onChanged?.() } catch (e) { toast.error((e as Error).message) }
  }

  async function retag(doc: RagDocument) {
    const next = window.prompt('Tags (comma separated):', doc.tags.join(', '))
    if (next === null) return
    try {
      await api.ragSetDocumentTags(doc.id, parseTags(next))
      await refresh()
      onChanged?.()
    } catch (e) {
      toast.error((e as Error).message)
    }
  }

  return (
    <main className="h-full min-w-0 flex-1 overflow-y-auto px-7 py-6 [scrollbar-gutter:stable] max-lg:p-4">
      <div className="mb-6">
        <h1 className="text-xl font-semibold">Knowledge</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Add documents, then retrieve cited passages. Agents can search the same
          corpus with the <code className="text-foreground">rag_search</code> tool.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        {/* Ingest */}
        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-4 flex items-center gap-2">
            <Plus className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Add a document</h2>
          </div>
          <div className="mb-3 flex gap-1">
            {(['text', 'file', 'url'] as const).map((m) => (
              <Button
                key={m}
                size="sm"
                variant={mode === m ? 'default' : 'outline'}
                onClick={() => setMode(m)}
                className="gap-1.5"
              >
                {m === 'text' ? <FileText className="size-3.5" /> : m === 'file' ? <Paperclip className="size-3.5" /> : <Link2 className="size-3.5" />}
                {m === 'text' ? 'Paste text' : m === 'file' ? 'Upload file' : 'From URL'}
              </Button>
            ))}
          </div>
          <Input
            className="mb-2"
            placeholder="Title (optional; first line is used if blank)"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <Input
            className="mb-2"
            placeholder="Tags (optional, comma separated)"
            value={tagInput}
            onChange={(e) => setTagInput(e.target.value)}
          />
          {mode === 'text' ? (
            <Textarea
              className="mb-3 min-h-[160px]"
              placeholder="Paste the document text…"
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          ) : mode === 'file' ? (
            <>
              <label className="mb-3 flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border bg-secondary/30 p-5 text-center text-sm text-muted-foreground hover:bg-secondary/50">
                <Paperclip className="size-5 text-primary" />
                <span className="font-medium text-foreground">{file ? file.name : 'Choose a PDF, DOCX, XLSX, Markdown, CSV, or text file'}</span>
                {file && <span>{Math.ceil(file.size / 1024)} KB</span>}
                <input
                  type="file"
                  className="sr-only"
                  accept=".pdf,.docx,.xlsx,.txt,.md,.markdown,.csv,.tsv,.json,.jsonl,.yaml,.yml,.xml,.html,.css,.js,.jsx,.ts,.tsx,.py,.sh,.sql,.log,.ini,.toml,text/*"
                  onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                />
              </label>
              <label className="mb-3 flex items-start gap-2 rounded-lg border border-border bg-secondary/20 px-3 py-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  className="mt-0.5 accent-[var(--primary)]"
                  checked={preferMarkitdown}
                  onChange={(e) => setPreferMarkitdown(e.target.checked)}
                />
                <span>Prefer MarkItDown</span>
              </label>
            </>
          ) : (
            <>
              <Input
                className="mb-3"
                placeholder="https://example.com/article"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
              <label className="mb-3 flex items-start gap-2 rounded-lg border border-border bg-secondary/20 px-3 py-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  className="mt-0.5 accent-[var(--primary)]"
                  checked={preferMarkitdown}
                  onChange={(e) => setPreferMarkitdown(e.target.checked)}
                />
                <span>Prefer MarkItDown</span>
              </label>
            </>
          )}
          <Button onClick={() => void ingest()} disabled={ingesting || !canIngest} className="gap-1.5">
            {ingesting ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
            {ingesting ? 'Ingesting…' : 'Ingest'}
          </Button>
        </section>

        {/* Search */}
        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-4 flex items-center gap-2">
            <Search className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Test retrieval</h2>
          </div>
          <div className="mb-3 flex gap-2">
            <Input
              placeholder="Ask something about your documents…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') void runSearch() }}
            />
            <Button onClick={() => void runSearch()} disabled={searching || !canSearch} className="gap-1.5">
              {searching ? <Loader2 className="size-4 animate-spin" /> : <Search className="size-4" />}
              Search
            </Button>
          </div>
          <Input
            className="mb-3"
            placeholder="Limit to tags (optional, comma separated)"
            value={searchTagInput}
            onChange={(e) => setSearchTagInput(e.target.value)}
          />
          {hits && hits.length === 0 && (
            <p className="text-sm text-muted-foreground">No matches. Ingest some documents first.</p>
          )}
          <div className="flex flex-col gap-2">
            {hits?.map((h, i) => (
              <div key={h.chunk_id ?? i} className="rounded-lg border border-border bg-secondary/40 p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2 text-xs">
                  <span className="min-w-0 max-w-full truncate font-medium text-foreground" title={h.source_label || h.title}>
                    {h.source_label || h.title}
                  </span>
                  {h.citation && <Badge variant="outline" className="shrink-0 font-mono">{h.citation}</Badge>}
                  {h.match_reasons?.map((reason) => (
                    <Badge key={reason} variant="secondary" className="shrink-0 capitalize">{reason}</Badge>
                  ))}
                  <Badge variant="outline" className="ml-auto shrink-0">score {h.score.toFixed(3)}</Badge>
                </div>
                <p className="line-clamp-4 text-sm text-muted-foreground" title={h.text}>{h.text}</p>
                <div className="mt-2 flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                  <span className="rounded-md bg-background/60 px-2 py-1">vector {formatScore(h.vector_score)}</span>
                  <span className="rounded-md bg-background/60 px-2 py-1">lexical {formatScore(h.lexical_score)}</span>
                  <span className="rounded-md bg-background/60 px-2 py-1">rerank {formatScore(h.rerank_score)}</span>
                  <span className="rounded-md bg-background/60 px-2 py-1">chunk {h.ordinal + 1}</span>
                </div>
              </div>
            ))}
          </div>
        </section>
      </div>

      {/* Document list */}
      <section className="mt-4 rounded-xl border border-border bg-card p-4">
        <div className="mb-4 flex items-center gap-2">
          <BookOpen className="size-4 text-primary" />
          <h2 className="text-base font-semibold">Documents</h2>
          <Badge variant="outline" className="ml-1">{docs.length}</Badge>
        </div>
        {docs.length === 0 ? (
          <p className="text-sm text-muted-foreground">No documents yet — add one above.</p>
        ) : (
          <div className="flex flex-col divide-y divide-border">
            {docs.map((d) => (
              <div key={d.id} className="flex items-center gap-3 py-2.5">
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium">{d.title}</div>
                  {d.source && d.source !== 'text' && (
                    <div className="truncate text-xs text-muted-foreground">{d.source}</div>
                  )}
                  {d.tags.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {d.tags.map((tag) => <Badge key={tag} variant="secondary">{tag}</Badge>)}
                    </div>
                  )}
                </div>
                <Badge variant="outline" className="shrink-0">
                  {d.chunks} chunk{d.chunks === 1 ? '' : 's'} · {d.dims}d
                </Badge>
                <Button
                  size="icon"
                  variant="ghost"
                  className="size-8 shrink-0 text-muted-foreground"
                  aria-label={`Edit tags for ${d.title}`}
                  onClick={() => void retag(d)}
                >
                  <Tags className="size-4" />
                </Button>
                <Button
                  size="icon"
                  variant="ghost"
                  className={cn('size-8 shrink-0 text-muted-foreground hover:text-destructive')}
                  aria-label={`Delete ${d.title}`}
                  onClick={() => void remove(d.id)}
                >
                  <Trash2 className="size-4" />
                </Button>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Retrieval settings */}
      <section className="mt-4 rounded-xl border border-border bg-card p-4">
        <div className="mb-1 flex items-center gap-2">
          <Search className="size-4 text-primary" />
          <h2 className="text-base font-semibold">Retrieval settings</h2>
          {staleDocs > 0 && (
            <Badge variant="destructive" className="ml-1">{staleDocs} doc{staleDocs === 1 ? '' : 's'} need reindex</Badge>
          )}
        </div>
        <p className="mb-3 text-xs text-muted-foreground">
          Ollama model names. Changing the embedding model marks existing documents
          stale until you reindex; reranker and context models are optional (blank = off).
        </p>
        <div className="grid gap-2 sm:grid-cols-3">
          <label className="text-xs text-muted-foreground">
            Embedding model
            <Input className="mt-1" value={embedModel} placeholder="nomic-embed-text"
                   onChange={(e) => setEmbedModel(e.target.value)} />
          </label>
          <label className="text-xs text-muted-foreground">
            Reranker model (optional)
            <Input className="mt-1" value={rerankModel} placeholder="e.g. ollama/qwen2.5-coder-7b:latest"
                   onChange={(e) => setRerankModel(e.target.value)} />
          </label>
          <label className="text-xs text-muted-foreground">
            Chunk-context model (optional)
            <Input className="mt-1" value={contextModel} placeholder="used when an ingest opts in"
                   onChange={(e) => setContextModel(e.target.value)} />
          </label>
        </div>
        <div className="mt-3 flex gap-2">
          <Button onClick={() => void saveModels()} disabled={savingModels} className="gap-1.5">
            {savingModels ? <Loader2 className="size-4 animate-spin" /> : null}
            Save
          </Button>
          <Button variant="outline" onClick={() => void reindex()} disabled={reindexing} className="gap-1.5">
            {reindexing ? <Loader2 className="size-4 animate-spin" /> : null}
            {reindexing ? 'Re-embedding…' : `Reindex${staleDocs ? ` (${staleDocs})` : ''}`}
          </Button>
        </div>
      </section>
    </main>
  )
}
