import { useEffect, useState } from 'react'
import { Check, Download, Loader2, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { VoiceModelJob, VoiceModelsResponse } from '../types'
import { api } from '../api'

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** Download / remove the Qwen3-TTS models the ComfyUI sidecar loads, from the app.
 *  Renders an opt-in notice when ComfyUI's models dir isn't locally manageable. */
export function VoiceModelsPanel() {
  const [data, setData] = useState<VoiceModelsResponse | null>(null)
  const [jobs, setJobs] = useState<Record<string, VoiceModelJob>>({})
  const [err, setErr] = useState('')

  async function refresh() {
    try { setData(await api.ttsModels()) } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
  }
  useEffect(() => { refresh() }, [])

  async function download(repo: string) {
    setErr('')
    try {
      const job = await api.ttsModelDownload(repo)
      setJobs((j) => ({ ...j, [repo]: job }))
      for (;;) {
        await sleep(1500)
        let cur: VoiceModelJob
        try { cur = await api.ttsModelJob(job.id) } catch { break }
        setJobs((j) => ({ ...j, [repo]: cur }))
        if (cur.status === 'done' || cur.status === 'error') {
          if (cur.status === 'error') setErr(cur.error || 'download failed')
          setJobs((j) => { const n = { ...j }; delete n[repo]; return n })
          await refresh()
          break
        }
      }
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
  }

  async function remove(repo: string) {
    setErr('')
    try { await api.ttsModelRemove(repo.split('/').pop() ?? repo); await refresh() }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
  }

  if (!data) return null

  return (
    <div className="mb-6 rounded-lg border border-border bg-card p-4">
      <div className="mb-1 text-sm font-medium">Voice models</div>
      {!data.available ? (
        <p className="text-xs text-muted-foreground">
          Managing models needs a ComfyUI on this machine. Set <code>AIDIR_COMFYUI_MODELS_DIR</code> to
          your ComfyUI <code>models</code> folder — or manage models on the machine running ComfyUI.
          (The node also auto-downloads what it needs on first use.)
        </p>
      ) : (
        <>
          <p className="mb-2 text-[11px] text-muted-foreground">
            Under <code>{data.root}</code>. Downloads use your Hugging Face login if set (avoids rate-limit stalls).
          </p>
          <div className="grid gap-1.5">
            {data.models.map((m) => {
              const job = jobs[m.repo]
              const downloading = m.downloading || job?.status === 'pending' || job?.status === 'running'
              const pct = downloading && m.size_gb
                ? Math.min(99, Math.round(((job?.downloaded_bytes ?? m.size_bytes) / (m.size_gb * 1e9)) * 100))
                : 0
              return (
                <div key={m.repo} className="flex items-center gap-2 rounded-md border border-border/60 px-2.5 py-1.5">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 text-sm">
                      {m.installed && <Check className="size-3.5 shrink-0 text-emerald-400" />}
                      <span className="truncate">{m.label}</span>
                      {m.required && <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">required</span>}
                    </div>
                    <div className="text-[11px] text-muted-foreground">
                      {m.feature} · ~{m.size_gb} GB{m.installed ? ` · ${(m.size_bytes / 1e9).toFixed(1)} GB on disk` : ''}
                    </div>
                  </div>
                  {downloading ? (
                    <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Loader2 className="size-3.5 animate-spin" />{pct}%
                    </span>
                  ) : m.installed ? (
                    <Button type="button" variant="ghost" size="sm" aria-label={`Remove ${m.label}`}
                      className="h-7 px-2 text-xs text-muted-foreground hover:text-red-400" onClick={() => remove(m.repo)}>
                      <Trash2 className="size-3.5" />
                    </Button>
                  ) : (
                    <Button type="button" variant="ghost" size="sm"
                      className="h-7 gap-1 px-2 text-xs" onClick={() => download(m.repo)}>
                      <Download className="size-3.5" />Download
                    </Button>
                  )}
                </div>
              )
            })}
          </div>
        </>
      )}
      {err && <div className="mt-2 text-xs text-red-400">{err}</div>}
    </div>
  )
}
