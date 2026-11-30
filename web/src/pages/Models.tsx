import { useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { Badge, useToast } from '../components/ui'
import type { ModelInfo, Settings } from '../types'

type ModelsResponse = { models: ModelInfo[]; pinned: string | null; default: string; source: string; policy: string }
type Budget = { today: { requests: number; cost_usd: number }; limits: Record<string, number> }

export default function Models() {
  const [data, setData] = useState<ModelsResponse | null>(null)
  const [budget, setBudget] = useState<Budget | null>(null)
  const [pin, setPin] = useState('')
  const [busy, setBusy] = useState(false)
  const toast = useToast()

  const load = () => {
    api.get<ModelsResponse>('/api/models').then((d) => {
      setData(d)
      setPin(d.pinned ?? '')
    }).catch(() => undefined)
    api.get<Budget>('/api/models/budget').then(setBudget).catch(() => undefined)
  }

  useEffect(() => {
    load()
  }, [])

  const savePin = async (value: string) => {
    setBusy(true)
    try {
      await api.put<{ settings: Settings }>('/api/settings', { model_pin: value || null })
      setPin(value)
      toast.push('ok', value ? `pinned ${value}` : 'pin cleared')
      load()
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot pin model')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="stack">
      <div className="row wrap">
        <div>
          <h1>Model Library</h1>
          <div className="muted small">
            Only OpenRouter models ending in <span className="mono">:free</span> can run. The catalog is cached
            server-side for 24 hours.
          </div>
        </div>
        <span className="grow" />
        <Badge tone="acc">{data?.source ?? '-'}</Badge>
      </div>

      <div className="grid cols-3">
        <div className="card">
          <div className="stat">
            <span className="stat-value">{data?.models.length ?? 0}</span>
            <span className="stat-label">free models available</span>
          </div>
        </div>
        <div className="card">
          <div className="stat">
            <span className="stat-value">{budget?.today.requests ?? 0}</span>
            <span className="stat-label">requests today</span>
          </div>
        </div>
        <div className="card">
          <div className="stat">
            <span className="stat-value">{budget?.limits.max_requests_per_run ?? '-'}</span>
            <span className="stat-label">requests allowed per run</span>
          </div>
        </div>
      </div>

      <div className="card col">
        <div className="card-title">
          <h3>Model routing</h3>
          {data?.pinned ? <Badge tone="ok">pinned</Badge> : <Badge>auto by role</Badge>}
        </div>
        <div className="row wrap">
          <select className="select" style={{ maxWidth: 420 }} value={pin} onChange={(e) => savePin(e.target.value)} disabled={busy}>
            <option value="">Automatic (router picks per role)</option>
            {(data?.models ?? []).map((model) => (
              <option key={model.id} value={model.id}>
                {model.id}
              </option>
            ))}
          </select>
          <span className="tiny muted">Pinning applies to every run started from now on.</span>
        </div>
      </div>

      <div className="card scroll-x">
        <table className="table">
          <thead>
            <tr>
              <th>Model</th>
              <th>Context</th>
              <th>Tools</th>
              <th>Policy</th>
            </tr>
          </thead>
          <tbody>
            {(data?.models ?? []).map((model) => (
              <tr key={model.id}>
                <td className="mono tiny">{model.id}</td>
                <td>{model.context ? `${Math.round(model.context / 1000)}k` : '-'}</td>
                <td>{model.tools ? 'yes' : 'unknown'}</td>
                <td>
                  <Badge tone="ok">free</Badge>
                </td>
              </tr>
            ))}
            {(data?.models ?? []).length === 0 && (
              <tr>
                <td colSpan={4} className="muted">
                  No catalog cached yet. The server fetches it on the first run, or set a pin manually.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
