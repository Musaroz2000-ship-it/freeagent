import { useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { Badge, useToast } from '../components/ui'
import type { Settings } from '../types'

export default function SettingsPage({ theme, onToggleTheme }: { theme: string; onToggleTheme: () => void }) {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [busy, setBusy] = useState(false)
  const toast = useToast()

  useEffect(() => {
    api.get<{ settings: Settings }>('/api/settings').then((d) => setSettings(d.settings)).catch(() => undefined)
  }, [])

  const update = async (patch: Partial<Settings>) => {
    setBusy(true)
    try {
      const data = await api.put<{ settings: Settings }>('/api/settings', patch)
      setSettings(data.settings)
      toast.push('ok', 'settings saved')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot save settings')
    } finally {
      setBusy(false)
    }
  }

  const changePassword = async () => {
    if (!current || !next) return
    setBusy(true)
    try {
      await api.post('/api/auth/password', { current_password: current, new_password: next })
      toast.push('ok', 'password changed, sign in again')
      setCurrent('')
      setNext('')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'password change failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="stack">
      <div>
        <h1>Settings</h1>
        <div className="muted small">Appearance, model policy, GitHub mode and account.</div>
      </div>

      <div className="grid cols-2">
        <div className="card col">
          <div className="card-title">
            <h3>Appearance</h3>
            <button className="btn sm" onClick={onToggleTheme}>
              {theme === 'dark' ? 'Switch to light' : 'Switch to dark'}
            </button>
          </div>
          <div className="small muted">The theme is stored per account and applied on load.</div>
        </div>

        <div className="card col">
          <div className="card-title">
            <h3>Model policy</h3>
            <Badge tone="ok">free only</Badge>
          </div>
          <label className="row">
            <input
              type="checkbox"
              checked={settings?.critic ?? false}
              disabled={busy}
              onChange={(e) => update({ critic: e.target.checked })}
            />
            independent LLM critic on verification (uses one extra request per task)
          </label>
          <label className="row">
            <input
              type="checkbox"
              checked={settings?.allow_catalog_fetch ?? true}
              disabled={busy}
              onChange={(e) => update({ allow_catalog_fetch: e.target.checked })}
            />
            fetch the free model catalog from OpenRouter
          </label>
          <div className="tiny muted">
            Pinned model: <span className="mono">{settings?.model_pin ?? 'automatic'}</span>
          </div>
        </div>

        <div className="card col">
          <div className="card-title">
            <h3>GitHub</h3>
            <Badge tone={settings?.github_configured ? 'ok' : 'warn'}>
              {settings?.github_configured ? 'token configured' : 'no token'}
            </Badge>
          </div>
          <div className="field">
            <label className="label" htmlFor="ghmode">
              Write mode
            </label>
            <select
              id="ghmode"
              className="select"
              value={settings?.github_mode ?? 'read'}
              disabled={busy}
              onChange={(e) => update({ github_mode: e.target.value })}
            >
              <option value="read">read only</option>
              <option value="write">write (needs confirm=true)</option>
              <option value="push">push (needs confirm=true)</option>
            </select>
          </div>
          <div className="tiny muted">
            The token is read from GITHUB_TOKEN on the server and never sent to the browser.
          </div>
        </div>

        <div className="card col">
          <div className="card-title">
            <h3>Account</h3>
          </div>
          <div className="field">
            <label className="label">Current password</label>
            <input className="input" type="password" value={current} onChange={(e) => setCurrent(e.target.value)} />
          </div>
          <div className="field">
            <label className="label">New password (8+ chars)</label>
            <input className="input" type="password" value={next} onChange={(e) => setNext(e.target.value)} />
          </div>
          <button className="btn primary" onClick={changePassword} disabled={busy || !current || !next}>
            Change password
          </button>
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <h3>Limits</h3>
        </div>
        <div className="kv">
          {Object.entries(settings?.limits ?? {}).map(([key, value]) => (
            <div key={key} style={{ display: 'contents' }}>
              <span className="k">{key.replace(/_/g, ' ')}</span>
              <span className="mono">{String(value)}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
