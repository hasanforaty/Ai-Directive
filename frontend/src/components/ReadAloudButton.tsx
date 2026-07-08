import { useEffect, useRef, useState } from 'react'
import { Loader2, Square, Volume2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import type { TtsStatus } from '../types'
import { api } from '../api'

// Voice is opt-in and off by default, so we fetch status once and share it
// across every message's button (no per-message /api/tts/status storm).
let statusPromise: Promise<TtsStatus> | null = null
const OFFLINE: TtsStatus = { enabled: false, reachable: false, backend: '', base: '', node_installed: false, voices: [] }
function loadStatus(): Promise<TtsStatus> {
  if (!statusPromise) statusPromise = api.ttsStatus().catch(() => OFFLINE)
  return statusPromise
}

const VOICE_KEY = 'aidir.tts.voice'
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** "Read aloud" for one assistant message: synthesise via /api/tts, poll, play.
 *  Renders nothing when voice is disabled, so chat stays clean unless opted in. */
export function ReadAloudButton({ text }: { text: string }) {
  const [status, setStatus] = useState<TtsStatus | null>(null)
  const [phase, setPhase] = useState<'idle' | 'loading' | 'playing' | 'error'>('idle')
  const [voice, setVoice] = useState<string>(() => localStorage.getItem(VOICE_KEY) ?? '')
  const [error, setError] = useState('')
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const cancelRef = useRef(false)

  useEffect(() => {
    let alive = true
    loadStatus().then((s) => {
      if (!alive) return
      setStatus(s)
      setVoice((v) => v || s.voices[0]?.id || '')
    })
    return () => {
      alive = false
      const a = audioRef.current
      if (a) { a.pause(); audioRef.current = null }
    }
  }, [])

  function stopAudio() {
    const a = audioRef.current
    if (a) { a.pause(); a.currentTime = 0 }
    audioRef.current = null
  }

  function pickVoice(id: string) {
    setVoice(id)
    localStorage.setItem(VOICE_KEY, id)
  }

  async function synthesizeAndPlay() {
    setError('')
    setPhase('loading')
    cancelRef.current = false
    try {
      let job = await api.ttsStart(text, voice || undefined)
      while (job.status === 'pending' || job.status === 'running') {
        await sleep(500)
        if (cancelRef.current) return
        job = await api.ttsJob(job.id)
      }
      if (job.status === 'error' || !job.audio_url) throw new Error(job.error || 'synthesis failed')
      const audio = new Audio(job.audio_url)
      audioRef.current = audio
      audio.onended = () => setPhase('idle')
      audio.onerror = () => { setPhase('error'); setError('playback failed') }
      await audio.play()
      setPhase('playing')
    } catch (e) {
      setPhase('error')
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  function onClick() {
    if (phase === 'playing') { stopAudio(); setPhase('idle'); return }
    if (phase === 'loading') { cancelRef.current = true; setPhase('idle'); return }
    void synthesizeAndPlay()
  }

  if (!status || !status.enabled) return null

  const unreachable = !status.reachable
  const title = unreachable
    ? `Voice sidecar (ComfyUI) not reachable at ${status.base}`
    : error || 'Read this message aloud'
  const Icon = phase === 'loading' ? Loader2 : phase === 'playing' ? Square : Volume2
  const label = phase === 'loading' ? 'Synthesizing…' : phase === 'playing' ? 'Stop' : 'Read aloud'

  return (
    <div className="mt-1.5 flex items-center gap-1.5">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        onClick={onClick}
        disabled={unreachable}
        title={title}
        aria-label={label}
        className="h-7 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
      >
        <Icon className={cn('size-3.5', phase === 'loading' && 'animate-spin')} />
        {label}
      </Button>
      {status.voices.length > 1 && (
        <select
          value={voice}
          onChange={(e) => pickVoice(e.target.value)}
          disabled={unreachable || phase === 'loading' || phase === 'playing'}
          aria-label="Voice"
          className="h-7 rounded-md border border-border bg-background px-1.5 text-xs text-muted-foreground"
        >
          {status.voices.map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}
        </select>
      )}
      {phase === 'error' && error && <span className="text-xs text-red-400">{error}</span>}
    </div>
  )
}
