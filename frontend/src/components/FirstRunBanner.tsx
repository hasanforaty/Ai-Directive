import { useEffect, useState } from 'react'
import { api } from '@/api'
import { Button } from '@/components/ui/button'
import type { Diagnostics, DiagnosticCheck } from '@/types'

/**
 * First-run health banner. Polls `/api/diagnostics` and, when the user can't yet
 * chat (no reachable Ollama / no models / no cloud keys), surfaces the specific
 * problem and its fix — including a one-click repoint to host.docker.internal
 * when the app runs in Docker. Renders nothing once everything is healthy.
 */
export function FirstRunBanner({ onFixed }: { onFixed?: () => void }) {
  const [diag, setDiag] = useState<Diagnostics | null>(null)
  const [dismissed, setDismissed] = useState(false)
  const [busy, setBusy] = useState(false)

  async function refresh() {
    try { setDiag(await api.diagnostics()) } catch { /* backend down — stay quiet */ }
  }
  // Re-check when the tab regains focus so a warning heals itself once the
  // user has, say, started Ollama — instead of sticking until a full reload.
  useEffect(() => {
    void refresh()
    const onVisible = () => { if (!document.hidden) void refresh() }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [])

  if (!diag || dismissed) return null
  const problems = diag.checks.filter((c) => c.level !== 'ok')
  if (problems.length === 0) return null

  async function applyHostFix(host: string) {
    setBusy(true)
    try {
      await api.updateSettings(host)
      await refresh()
      onFixed?.()
    } finally {
      setBusy(false)
    }
  }

  const worst = problems.some((c) => c.level === 'error') ? 'error' : 'warn'
  const tone = worst === 'error'
    ? 'border-red-900/60 bg-red-500/10'
    : 'border-amber-900/60 bg-amber-500/10'

  return (
    <div className={`flex items-start gap-3 border-b px-5 py-3 text-sm ${tone}`}>
      <div className="min-w-0 flex-1 space-y-2">
        {problems.map((c: DiagnosticCheck) => (
          <div key={c.id} className="min-w-0">
            <span className="font-medium">{c.title}.</span>{' '}
            <span className="text-muted-foreground">{c.detail}</span>
            {c.fix && <span className="text-muted-foreground"> {c.fix}</span>}
            {c.fix_action?.kind === 'set_ollama_host' && (
              <Button
                size="sm"
                variant="outline"
                className="ml-2 h-6 px-2"
                disabled={busy}
                onClick={() => void applyHostFix(c.fix_action!.host)}
              >
                {busy ? 'Applying…' : c.fix_action.label}
              </Button>
            )}
          </div>
        ))}
      </div>
      <button
        className="shrink-0 text-muted-foreground hover:text-foreground"
        onClick={() => setDismissed(true)}
        aria-label="Dismiss"
      >
        ✕
      </button>
    </div>
  )
}
