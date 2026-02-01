import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Settings } from '../types'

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
    const updated = await api.updateSettings(host.trim())
    setSettings(updated)
    setSaving(false)
    onSaved()
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h2>Settings</h2>

        <label className="field">
          <span>Ollama host</span>
          <input value={host} onChange={(e) => setHost(e.target.value)} placeholder="http://localhost:11434" />
          <small>
            Point this at your RTX 4060 PC over the LAN (e.g. http://192.168.1.50:11434) to use its GPU.
            {settings && (
              <> Status:{' '}
                <b className={settings.ollama_reachable ? 'ok' : 'bad'}>
                  {settings.ollama_reachable ? 'reachable' : 'not reachable'}
                </b>
              </>
            )}
          </small>
        </label>

        <div className="field">
          <span>Cloud providers</span>
          <ul className="provider-list">
            {settings &&
              Object.entries(settings.providers).map(([name, present]) => (
                <li key={name}>
                  <b className={present ? 'ok' : 'bad'}>{present ? '✓' : '○'}</b> {name}
                  {!present && <em> — set the API key in backend/.env</em>}
                </li>
              ))}
          </ul>
        </div>

        <div className="modal-actions">
          <button className="ghost" onClick={onClose}>Close</button>
          <button onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        </div>
      </div>
    </div>
  )
}
