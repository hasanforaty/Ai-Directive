import { useEffect, useState } from 'react'
import { CheckCircle2, Circle } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '../api'
import type { Settings } from '../types'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

interface Props {
  onClose: () => void
  onSaved: () => void
}

export function SettingsModal({ onClose, onSaved }: Props) {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [host, setHost] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    void api.settings().then((s) => {
      setSettings(s)
      setHost(s.ollama_host)
    })
  }, [])

  async function save() {
    setSaving(true)
    try {
      const updated = await api.updateSettings(host.trim())
      setSettings(updated)
      onSaved()
      toast.success('Settings saved', {
        description: updated.ollama_reachable ? 'Ollama is reachable.' : 'Ollama is not reachable yet.',
      })
    } catch (e) {
      toast.error('Could not save settings', { description: (e as Error).message })
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Settings</DialogTitle>
          <DialogDescription>Connection and provider status.</DialogDescription>
        </DialogHeader>

        <div className="space-y-5 py-1">
          <div className="space-y-2">
            <Label htmlFor="ollama-host">Ollama host</Label>
            <Input
              id="ollama-host"
              value={host}
              onChange={(e) => setHost(e.target.value)}
              placeholder="http://localhost:11434"
            />
            <p className="text-xs leading-relaxed text-muted-foreground">
              Point this at your RTX 4060 PC over the LAN (e.g. http://192.168.1.50:11434) to use its GPU.
              {settings && (
                <>
                  {' '}Status:{' '}
                  <span className={settings.ollama_reachable ? 'font-medium text-emerald-400' : 'font-medium text-red-400'}>
                    {settings.ollama_reachable ? 'reachable' : 'not reachable'}
                  </span>
                </>
              )}
            </p>
          </div>

          <div className="space-y-2">
            <Label>Cloud providers</Label>
            <ul className="space-y-1.5 text-sm">
              {settings &&
                Object.entries(settings.providers).map(([name, present]) => (
                  <li key={name} className="flex items-center gap-2">
                    {present
                      ? <CheckCircle2 className="size-4 text-emerald-400" />
                      : <Circle className="size-4 text-muted-foreground" />}
                    <span className="capitalize">{name}</span>
                    {!present && <span className="text-xs text-muted-foreground">— set the API key in backend/.env</span>}
                  </li>
                ))}
            </ul>
          </div>
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Close</Button>
          <Button onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
