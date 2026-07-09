import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, AudioLines, Loader2, Plus, Square, Trash2, Volume2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import type { TtsStatus, TtsVoice } from '../types'
import { api } from '../api'
import { VoiceModelsPanel } from './VoiceModelsPanel'

const SAMPLE = 'The quick brown fox jumps over the lazy dog.'
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** Voice bank management (Phase 1): create/preview/delete designed voices, and
 *  see the ComfyUI sidecar status. Presets are read-only (they come from the node). */
export function VoicesPage() {
  const [status, setStatus] = useState<TtsStatus | null>(null)
  const [voices, setVoices] = useState<TtsVoice[]>([])
  const [name, setName] = useState('')
  const [instruct, setInstruct] = useState('')
  const [seed, setSeed] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [previewing, setPreviewing] = useState<string | null>(null)
  const audioRef = useRef<HTMLAudioElement | null>(null)
  // clone-a-voice form
  const [cloneName, setCloneName] = useState('')
  const [cloneRefText, setCloneRefText] = useState('')
  const [cloneSeed, setCloneSeed] = useState('')
  const [cloneConsent, setCloneConsent] = useState(false)
  const [cloneBusy, setCloneBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement | null>(null)

  async function refresh() {
    const [st, list] = await Promise.all([api.ttsStatus(), api.ttsVoices().catch(() => [])])
    setStatus(st)
    setVoices(list)
  }

  useEffect(() => {
    refresh().catch((e) => setError(e instanceof Error ? e.message : String(e)))
    return () => { audioRef.current?.pause(); audioRef.current = null }
  }, [])

  async function createVoice() {
    setError('')
    setBusy(true)
    try {
      const seedNum = seed.trim() ? Number(seed.trim()) : undefined
      if (seedNum !== undefined && !Number.isFinite(seedNum)) throw new Error('seed must be a number')
      await api.ttsCreateVoice(name.trim(), instruct.trim(), seedNum)
      setName(''); setInstruct(''); setSeed('')
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  async function cloneVoice() {
    setError('')
    const file = fileRef.current?.files?.[0]
    if (!file) { setError('choose a reference audio file first'); return }
    setCloneBusy(true)
    try {
      const seedNum = cloneSeed.trim() ? Number(cloneSeed.trim()) : undefined
      if (seedNum !== undefined && !Number.isFinite(seedNum)) throw new Error('seed must be a number')
      await api.ttsCloneVoice(file, cloneName.trim(), cloneRefText.trim(), cloneConsent, seedNum)
      setCloneName(''); setCloneRefText(''); setCloneSeed(''); setCloneConsent(false)
      if (fileRef.current) fileRef.current.value = ''
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setCloneBusy(false)
    }
  }

  async function removeVoice(id: string) {
    setError('')
    try {
      await api.ttsDeleteVoice(id)
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  function stopPreview() {
    audioRef.current?.pause()
    audioRef.current = null
    setPreviewing(null)
  }

  async function preview(voice: TtsVoice) {
    if (previewing) { stopPreview(); return }
    setError('')
    setPreviewing(voice.id)
    try {
      let job = await api.ttsStart(SAMPLE, voice.id)
      while (job.status === 'pending' || job.status === 'running') {
        await sleep(500)
        job = await api.ttsJob(job.id)
      }
      if (job.status === 'error' || !job.audio_url) throw new Error(job.error || 'synthesis failed')
      const audio = new Audio(job.audio_url)
      audioRef.current = audio
      audio.onended = () => setPreviewing(null)
      audio.onerror = () => { setError('playback failed'); setPreviewing(null) }
      await audio.play()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setPreviewing(null)
    }
  }

  const presets = voices.filter((v) => v.kind === 'preset')
  const saved = voices.filter((v) => v.kind !== 'preset')
  const canCreate = Boolean(name.trim() && instruct.trim()) && !busy && status?.enabled && status.reachable

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col overflow-y-auto">
      <div className="mx-auto w-full max-w-3xl p-6">
        <div className="mb-1 flex items-center gap-2">
          <AudioLines className="size-5 text-primary" />
          <h1 className="text-lg font-semibold">Voices</h1>
        </div>
        <p className="mb-5 text-sm text-muted-foreground">
          Text-to-speech voices for “Read aloud”. Presets come from the model; designed
          voices are yours — describe a voice and reuse it by name.
        </p>

        {!status ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" /> Loading…
          </div>
        ) : !status.enabled ? (
          <div className="rounded-lg border border-border bg-card p-4 text-sm text-muted-foreground">
            Voice is <span className="text-foreground">off by default</span>. Enable it by
            setting <code className="rounded bg-muted px-1">AIDIR_VOICE_ENABLED=1</code> and
            running a ComfyUI + ComfyUI-Qwen-TTS sidecar. See{' '}
            <code className="rounded bg-muted px-1">docs/backend/tts.md</code> for setup.
          </div>
        ) : (
          <>
            <div className="mb-5 rounded-lg border border-border bg-card p-3 text-xs">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-foreground">
                <span>backend: <span className="text-foreground">{status.backend}</span></span>
                <span>sidecar: <span className="text-foreground">{status.base}</span></span>
                <Badge ok={status.reachable} on="reachable" off="unreachable" />
                <Badge ok={status.node_installed} on="Qwen-TTS node" off="node missing" />
              </div>
              {!status.reachable && (
                <div className="mt-2 flex items-start gap-1.5 text-amber-400">
                  <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                  <span>ComfyUI isn’t reachable — start it on {status.base} (or set AIDIR_COMFYUI_BASE).</span>
                </div>
              )}
            </div>

            {/* Manage the Qwen3-TTS models the sidecar loads */}
            <VoiceModelsPanel />

            {/* Create a designed voice */}
            <div className="mb-6 rounded-lg border border-border bg-card p-4">
              <div className="mb-2 text-sm font-medium">Design a voice</div>
              <div className="grid gap-2">
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Name (e.g. Documentary Narrator)"
                  aria-label="Voice name"
                  className="h-9 rounded-md border border-border bg-background px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
                <Textarea
                  value={instruct}
                  onChange={(e) => setInstruct(e.target.value)}
                  placeholder="Describe the voice: e.g. a calm, deep, middle-aged male narrator with a measured pace"
                  aria-label="Voice description"
                  className="min-h-20 bg-background text-sm"
                />
                <div className="flex items-center gap-2">
                  <input
                    value={seed}
                    onChange={(e) => setSeed(e.target.value)}
                    inputMode="numeric"
                    placeholder="Seed (optional)"
                    aria-label="Seed"
                    className="h-9 w-40 rounded-md border border-border bg-background px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  />
                  <Button type="button" size="sm" className="gap-1.5" onClick={createVoice} disabled={!canCreate}>
                    {busy ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
                    Save voice
                  </Button>
                </div>
              </div>
            </div>

            {/* Clone a voice from a recording (consent-gated, sensitive) */}
            <div className="mb-6 rounded-lg border border-border bg-card p-4">
              <div className="mb-1 flex items-center gap-2 text-sm font-medium">
                Clone a voice
                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-400">sensitive</span>
              </div>
              <p className="mb-2 text-xs text-muted-foreground">
                Upload a short, clean recording (a few seconds). Cloned voices are stored
                first-party and never exported over the API.
              </p>
              <div className="grid gap-2">
                <input
                  value={cloneName}
                  onChange={(e) => setCloneName(e.target.value)}
                  placeholder="Name (e.g. My Voice)"
                  aria-label="Cloned voice name"
                  className="h-9 rounded-md border border-border bg-background px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
                <input
                  ref={fileRef}
                  type="file"
                  accept="audio/*"
                  aria-label="Reference audio"
                  className="text-xs text-muted-foreground file:mr-3 file:rounded-md file:border file:border-border file:bg-secondary file:px-3 file:py-1.5 file:text-xs file:text-foreground"
                />
                <Textarea
                  value={cloneRefText}
                  onChange={(e) => setCloneRefText(e.target.value)}
                  placeholder="Transcript of the recording (recommended for better quality)"
                  aria-label="Reference transcript"
                  className="min-h-16 bg-background text-sm"
                />
                <label className="flex items-start gap-2 text-xs text-muted-foreground">
                  <input type="checkbox" checked={cloneConsent} onChange={(e) => setCloneConsent(e.target.checked)} className="mt-0.5" />
                  <span>I confirm I have the right and consent to clone this voice.</span>
                </label>
                <div className="flex items-center gap-2">
                  <input
                    value={cloneSeed}
                    onChange={(e) => setCloneSeed(e.target.value)}
                    inputMode="numeric"
                    placeholder="Seed (optional)"
                    aria-label="Clone seed"
                    className="h-9 w-40 rounded-md border border-border bg-background px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  />
                  <Button type="button" size="sm" className="gap-1.5" onClick={cloneVoice}
                    disabled={cloneBusy || !cloneName.trim() || !cloneConsent || !status.reachable}>
                    {cloneBusy ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
                    Clone voice
                  </Button>
                </div>
              </div>
            </div>

            {error && (
              <div className="mb-4 rounded-md border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">{error}</div>
            )}

            <VoiceList title="Your designed voices" voices={saved} empty="No designed voices yet — create one above."
              previewing={previewing} onPreview={preview} onDelete={removeVoice} deletable />
            <VoiceList title="Presets (from the model)" voices={presets} empty="No presets found."
              previewing={previewing} onPreview={preview} onDelete={removeVoice} />
          </>
        )}
      </div>
    </div>
  )
}

function Badge({ ok, on, off }: { ok: boolean; on: string; off: string }) {
  return (
    <span className={cn('rounded px-1.5 py-0.5 text-[11px]', ok ? 'bg-emerald-500/15 text-emerald-400' : 'bg-red-500/15 text-red-400')}>
      {ok ? on : off}
    </span>
  )
}

function VoiceList({ title, voices, empty, previewing, onPreview, onDelete, deletable }: {
  title: string
  voices: TtsVoice[]
  empty: string
  previewing: string | null
  onPreview: (v: TtsVoice) => void
  onDelete: (id: string) => void
  deletable?: boolean
}) {
  return (
    <div className="mb-6">
      <div className="mb-2 text-sm font-medium">{title}</div>
      {voices.length === 0 ? (
        <div className="text-xs text-muted-foreground">{empty}</div>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {voices.map((v) => (
            <li key={v.id} className="flex items-center gap-3 rounded-md border border-border bg-card px-3 py-2">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 text-sm">
                  <span className="truncate font-medium">{v.label}</span>
                  {v.sensitive && <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-400">sensitive</span>}
                </div>
                {v.instruct && <div className="truncate text-xs text-muted-foreground">{v.instruct}</div>}
              </div>
              <Button
                type="button" variant="ghost" size="sm"
                className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
                onClick={() => onPreview(v)}
                aria-label={previewing === v.id ? 'Stop preview' : 'Preview voice'}
              >
                {previewing === v.id ? <Square className="size-3.5" /> : <Volume2 className="size-3.5" />}
                {previewing === v.id ? 'Stop' : 'Preview'}
              </Button>
              {deletable && (
                <Button
                  type="button" variant="ghost" size="sm"
                  className="h-7 px-2 text-xs text-muted-foreground hover:text-red-400"
                  onClick={() => onDelete(v.id)}
                  aria-label="Delete voice"
                >
                  <Trash2 className="size-3.5" />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
