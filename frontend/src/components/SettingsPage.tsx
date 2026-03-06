import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, KeyRound, Lock, Server, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { Settings } from '../types'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

interface Props {
  onSaved: () => void
}

const SOURCE_LABEL: Record<string, string> = {
  env: 'env',
  encrypted: 'encrypted',
  locked: 'locked',
  invalid: 'invalid',
  keychain: 'keychain',
  none: 'not set',
}

function sourceTone(source: string) {
  if (source === 'env' || source === 'encrypted' || source === 'keychain') return 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300'
  if (source === 'locked' || source === 'invalid') return 'border-amber-900/60 bg-amber-500/10 text-amber-300'
  return 'border-border bg-secondary text-muted-foreground'
}

export function SettingsPage({ onSaved }: Props) {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [host, setHost] = useState('')
  const [keys, setKeys] = useState<Record<string, string>>({})
  const [savingHost, setSavingHost] = useState(false)
  const [savingProvider, setSavingProvider] = useState<string | null>(null)

  async function load() {
    const s = await api.settings()
    setSettings(s)
    setHost(s.ollama_host)
  }

  useEffect(() => { void load() }, [])

  async function saveHost() {
    setSavingHost(true)
    try {
      const updated = await api.updateSettings(host.trim())
      setSettings(updated)
      onSaved()
      toast.success('Settings saved', {
        description: updated.ollama_reachable ? 'Ollama is reachable.' : 'Ollama is not reachable yet.',
      })
    } catch (e) {
      toast.error('Could not save Ollama host', { description: (e as Error).message })
    } finally {
      setSavingHost(false)
    }
  }

  async function saveProvider(provider: string) {
    const key = keys[provider]?.trim()
    if (!key) return
    setSavingProvider(provider)
    try {
      const updated = await api.updateProviderKey(provider, key)
      setSettings(updated)
      setKeys((prev) => ({ ...prev, [provider]: '' }))
      onSaved()
      toast.success(`${provider} key saved`)
    } catch (e) {
      toast.error(`Could not save ${provider} key`, { description: (e as Error).message })
    } finally {
      setSavingProvider(null)
    }
  }

  async function removeProvider(provider: string) {
    setSavingProvider(provider)
    try {
      const updated = await api.deleteProviderKey(provider)
      setSettings(updated)
      onSaved()
      toast.success(`${provider} encrypted key removed`)
    } catch (e) {
      toast.error(`Could not remove ${provider} key`, { description: (e as Error).message })
    } finally {
      setSavingProvider(null)
    }
  }

  if (!settings) {
    return (
      <main className="h-full min-w-0 flex-1 overflow-y-auto p-6 max-lg:p-4">
        <p className="text-sm text-muted-foreground">Loading settings…</p>
      </main>
    )
  }

  return (
    <main className="h-full min-w-0 flex-1 overflow-y-auto px-7 py-6 [scrollbar-gutter:stable] max-lg:p-4">
      <div className="mb-6">
        <h1 className="text-xl font-semibold">Settings</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Configure local model access and encrypted cloud provider keys.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-4 flex items-center gap-2">
            <Server className="size-4 text-primary" />
            <h2 className="text-base font-semibold">Ollama</h2>
            <Badge variant="outline" className={cn(
              'ml-auto',
              settings.ollama_reachable ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-red-900/60 bg-red-500/10 text-red-300',
            )}>
              {settings.ollama_reachable ? 'reachable' : 'not reachable'}
            </Badge>
          </div>
          <div className="space-y-2">
            <Label htmlFor="ollama-host">Ollama host</Label>
            <Input
              id="ollama-host"
              value={host}
              onChange={(e) => setHost(e.target.value)}
              placeholder="http://localhost:11434"
            />
            <p className="text-xs leading-relaxed text-muted-foreground">
              Use localhost for this machine, or a LAN URL for another Ollama box.
            </p>
          </div>
          <div className="mt-4 flex justify-end">
            <Button onClick={saveHost} disabled={savingHost || !host.trim()}>{savingHost ? 'Saving…' : 'Save Ollama host'}</Button>
          </div>
        </section>

        <section className="rounded-xl border border-border bg-card p-4">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-center gap-2">
              <KeyRound className="size-4 text-primary" />
              <h2 className="text-base font-semibold">Cloud API keys</h2>
            </div>
            <Badge variant="outline" className={cn(
              settings.secrets_key_configured ? 'border-emerald-900/50 bg-emerald-500/10 text-emerald-300' : 'border-amber-900/60 bg-amber-500/10 text-amber-300',
            )}>
              <Lock className="mr-1 size-3.5" />
              {settings.secrets_key_configured ? 'encryption enabled' : 'encryption key missing'}
            </Badge>
          </div>

          {!settings.secrets_key_configured && (
            <div className="mb-4 rounded-lg border border-amber-900/60 bg-amber-500/10 p-3 text-sm text-amber-200">
              <div className="flex gap-2">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                <p>
                  Set <code>{settings.secrets_key_env}</code> in the backend environment before saving API keys.
                  Existing encrypted keys stay locked until the same value is restored.
                </p>
              </div>
            </div>
          )}

          <div className="space-y-3">
            {Object.entries(settings.providers).map(([provider, status]) => (
              <div key={provider} className="rounded-lg border border-border bg-secondary/30 p-3">
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  {status.present ? <CheckCircle2 className="size-4 text-emerald-400" /> : <Lock className="size-4 text-muted-foreground" />}
                  <div className="min-w-0 flex-1">
                    <div className="font-medium capitalize">{provider}</div>
                    <div className="text-xs text-muted-foreground">{status.env_name}</div>
                  </div>
                  <Badge variant="outline" className={sourceTone(status.source)}>{SOURCE_LABEL[status.source]}</Badge>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Input
                    type="password"
                    value={keys[provider] ?? ''}
                    onChange={(e) => setKeys((prev) => ({ ...prev, [provider]: e.target.value }))}
                    placeholder={status.source === 'env' ? 'Env var wins over saved keys' : 'Paste a new API key'}
                    disabled={!settings.secrets_key_configured}
                    className="min-w-[240px] flex-1"
                  />
                  <Button
                    onClick={() => void saveProvider(provider)}
                    disabled={!settings.secrets_key_configured || savingProvider === provider || !keys[provider]?.trim()}
                  >
                    {savingProvider === provider ? 'Saving…' : 'Save key'}
                  </Button>
                  <Button
                    variant="secondary"
                    size="icon"
                    title="Remove encrypted key"
                    disabled={!status.stored || savingProvider === provider}
                    onClick={() => void removeProvider(provider)}
                  >
                    <Trash2 className="size-4" />
                  </Button>
                </div>
                {status.source === 'env' && (
                  <p className="mt-2 text-xs text-muted-foreground">
                    The environment variable is currently active. A saved encrypted key will be used only when the env var is removed.
                  </p>
                )}
                {status.source === 'locked' && (
                  <p className="mt-2 text-xs text-amber-300">
                    An encrypted key exists, but the backend encryption key is missing.
                  </p>
                )}
              </div>
            ))}
          </div>
        </section>
      </div>
    </main>
  )
}
