import { useEffect, useMemo, useState } from 'react'
import { api, ApiError } from '../api'
import { Badge, useToast, timeAgo } from '../components/ui'
import type {
  AiWeights,
  ModelInfo,
  ModelStats,
  PrimaryStatus,
  Project,
  ProviderHealthState,
  ProvidersResponse,
  SelectionHistoryItem,
  Settings,
} from '../types'

type ModelsResponse = {
  models: ModelInfo[]
  pinned: string | null
  default: string
  source: string
  policy: string
  ready_providers: string[]
  providers: Record<string, { source: string; fetched_at: number | null; error: string | null; count: number }>
}

const TABS = [
  ['providers', 'Providers'],
  ['models', 'Models'],
  ['stats', 'Requests'],
  ['history', 'History'],
  ['settings', 'Settings'],
] as const
type Tab = (typeof TABS)[number][0]

const KINDS = ['chat', 'coding', 'analysis', 'planning', 'review']
const PROVIDERS = ['openrouter', 'google', 'groq', 'cerebras', 'mistral', 'ollama']
const WINDOWS = [
  [24, '24h'],
  [168, '7d'],
  [720, '30d'],
  [0, 'all'],
] as const

function Stat({ value, label }: { value: string | number; label: string }) {
  return (
    <div className="card">
      <div className="stat">
        <span className="stat-value">{value}</span>
        <span className="stat-label">{label}</span>
      </div>
    </div>
  )
}

function NumInput({
  value,
  onChange,
  min,
  max,
  step = 1,
  disabled,
}: {
  value: number
  onChange: (value: number) => void
  min?: number
  max?: number
  step?: number
  disabled?: boolean
}) {
  return (
    <input
      className="input num-input"
      type="number"
      value={Number.isFinite(value) ? value : 0}
      min={min}
      max={max}
      step={step}
      disabled={disabled}
      onChange={(event) => onChange(Number(event.target.value))}
    />
  )
}

function pct(used: number, limit: number): number {
  if (!limit) return 0
  return Math.min(100, Math.round((used / limit) * 100))
}

export default function Models() {
  const [tab, setTab] = useState<Tab>('providers')
  const [data, setData] = useState<ModelsResponse | null>(null)
  const [providers, setProviders] = useState<ProvidersResponse | null>(null)
  const [primary, setPrimary] = useState<PrimaryStatus | null>(null)
  const [stats, setStats] = useState<ModelStats | null>(null)
  const [history, setHistory] = useState<SelectionHistoryItem[]>([])
  const [settings, setSettings] = useState<Settings | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [projectId, setProjectId] = useState('')
  const [hours, setHours] = useState(24)
  const [pin, setPin] = useState('')
  const [busy, setBusy] = useState(false)
  const [weights, setWeights] = useState<AiWeights | null>(null)
  const [limits, setLimits] = useState<Record<string, number>>({})
  const [circuit, setCircuit] = useState({ failure_threshold: 3, cooldown_s: 60, max_cooldown_s: 900 })
  const toast = useToast()

  const load = () => {
    api
      .get<ModelsResponse>('/api/models')
      .then((d) => {
        setData(d)
        setPin(d.pinned ?? '')
      })
      .catch(() => undefined)
    api.get<ProvidersResponse>('/api/models/providers').then(setProviders).catch(() => undefined)
    api.get<PrimaryStatus>('/api/models/primary').then(setPrimary).catch(() => undefined)
    api
      .get<{ settings: Settings }>('/api/settings')
      .then(({ settings: next }) => {
        setSettings(next)
        setWeights(next.effective_weights ?? null)
        setLimits(next.provider_limits ?? {})
        setCircuit(next.circuit ?? { failure_threshold: 3, cooldown_s: 60, max_cooldown_s: 900 })
      })
      .catch(() => undefined)
    api
      .get<{ projects: Project[] }>('/api/projects')
      .then((d) => {
        setProjects(d.projects)
        setProjectId((prev) => prev || d.projects[0]?.id || '')
      })
      .catch(() => undefined)
  }

  const loadStats = (window: number) => {
    api.get<ModelStats>(`/api/models/stats?hours=${window}`).then(setStats).catch(() => undefined)
  }

  const loadHistory = () => {
    api
      .get<{ history: SelectionHistoryItem[] }>('/api/models/history?limit=50')
      .then((d) => setHistory(d.history))
      .catch(() => undefined)
  }

  useEffect(() => {
    load()
    loadHistory()
  }, [])

  useEffect(() => {
    loadStats(hours)
  }, [hours])

  const act = async (fn: () => Promise<unknown>, message: string) => {
    setBusy(true)
    try {
      await fn()
      toast.push('ok', message)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'request failed')
    } finally {
      setBusy(false)
    }
  }

  const providerRows = useMemo(
    () => Object.values(providers?.providers ?? {}).sort((a, b) => a.provider.localeCompare(b.provider)),
    [providers],
  )
  const readyCount = providers?.ready_providers.length ?? 0
  const project = projects.find((item) => item.id === projectId)
  const projectPin = (project?.config as Record<string, unknown> | undefined)?.model_pin as string | undefined

  const savePin = (value: string) =>
    act(async () => {
      await api.put('/api/settings', { model_pin: value || null })
      load()
    }, value ? `pinned ${value} globally` : 'global pin cleared')

  const saveProjectPin = (model: string | null) => {
    if (!projectId) {
      toast.push('err', 'select a project first')
      return
    }
    return act(async () => {
      if (model) await api.put(`/api/projects/${projectId}/model`, { model })
      else await api.del(`/api/projects/${projectId}/model`)
      load()
    }, model ? `pinned ${model} for this project` : 'project pin cleared')
  }

  const refreshCatalog = () =>
    act(async () => {
      const result = await api.post<{ models: number; source: string }>('/api/models/refresh')
      toast.push('ok', `catalog refreshed: ${result.models} free models (${result.source})`)
      load()
    }, 'catalog refreshed')

  const saveWeights = () =>
    act(async () => {
      await api.put('/api/settings', {
        ai_weights: { kinds: weights?.kinds ?? {}, providers: weights?.providers ?? {} },
      })
      load()
    }, 'selection weights saved')

  const resetWeights = () =>
    act(async () => {
      await api.put('/api/settings', { ai_weights: { kinds: {}, providers: {} } })
      load()
    }, 'weights reset to defaults')

  const saveLimits = () =>
    act(async () => {
      await api.put('/api/settings', { provider_limits: limits })
      load()
    }, 'daily limits saved')

  const saveCircuit = () =>
    act(async () => {
      await api.put('/api/settings', { circuit })
      load()
    }, 'circuit breaker saved')

  const setKindWeight = (kind: string, key: 'context' | 'latency', value: number) =>
    setWeights((current) =>
      current
        ? { ...current, kinds: { ...current.kinds, [kind]: { ...current.kinds[kind], [key]: value } } }
        : current,
    )

  const setAffinity = (kind: string, provider: string, value: number) =>
    setWeights((current) =>
      current
        ? {
            ...current,
            providers: { ...current.providers, [kind]: { ...current.providers[kind], [provider]: value } },
          }
        : current,
    )

  return (
    <div className="stack">
      <div className="row wrap">
        <div>
          <h1>AI Router</h1>
          <div className="muted small">
            Providers, free models, quotas, request statistics and selection weights. Keys never leave the server.
          </div>
        </div>
        <span className="grow" />
        <Badge tone="acc">{data?.source ?? '-'}</Badge>
        <button className="btn sm" onClick={refreshCatalog} disabled={busy}>
          Refresh catalog
        </button>
      </div>

      <div className="grid cols-4">
        <Stat value={`${readyCount}/${providerRows.length || 0}`} label="providers ready" />
        <Stat value={data?.models.length ?? 0} label="free models" />
        <Stat
          value={stats?.attempts ?? 0}
          label={`requests (${WINDOWS.find((w) => w[0] === hours)?.[1] ?? '24h'})`}
        />
        <Stat value={stats?.failovers ?? 0} label="failover switches" />
      </div>

      <div className="tabs">
        {TABS.map(([key, label]) => (
          <button key={key} className={`tab ${tab === key ? 'active' : ''}`} onClick={() => setTab(key)}>
            {label}
          </button>
        ))}
      </div>

      {tab === 'providers' && (
        <div className="stack">
          <div className="card">
            <div className="row wrap">
              <div>
                <h2 className="h2">Primary model (ChatGPT)</h2>
                <div className="muted small">
                  Official OpenAI API only. A ChatGPT subscription does not include API access.
                </div>
              </div>
              <span className="grow" />
              {primary?.enabled ? <Badge tone="ok">enabled</Badge> : <Badge tone="warn">off</Badge>}
            </div>
            <div className="muted small" style={{ marginTop: 8 }}>
              {primary?.enabled
                ? `Model: ${primary.model ?? '-'} · billed per token by OpenAI · free models remain the fallback.`
                : primary?.note}
            </div>
            {!primary?.enabled && (
              <div className="mono tiny" style={{ marginTop: 8 }}>
                export {primary?.key_env ?? 'OPENAI_API_KEY'}=sk-... · export {primary?.opt_in_env ?? 'FREEAGENT_ALLOW_PAID_PRIMARY'}=1
              </div>
            )}
            <div className="row wrap" style={{ marginTop: 8, gap: 8 }}>
              {(primary?.options ?? []).map((option) => (
                <span key={option.id} className="tiny muted" title={option.note}>
                  {option.id}
                </span>
              ))}
            </div>
          </div>
          <div className="card scroll-x">
            <table className="table panel-table">
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Status</th>
                  <th>Circuit</th>
                  <th>Quota today</th>
                  <th>Left</th>
                  <th>Errors</th>
                  <th>Last success</th>
                  <th>Latency</th>
                </tr>
              </thead>
              <tbody>
                {providerRows.map((row: ProviderHealthState) => (
                  <tr key={row.provider}>
                    <td className="mono tiny">
                      {row.provider} {row.paid ? <Badge tone="warn">paid</Badge> : null}
                    </td>
                    <td>{row.ready ? <Badge tone="ok">ready</Badge> : <Badge tone="warn">no key</Badge>}</td>
                    <td>
                      {row.circuit_open ? (
                        <Badge tone="err">open {Math.ceil(row.cooldown_remaining_s)}s</Badge>
                      ) : (
                        <Badge tone="ok">closed</Badge>
                      )}
                    </td>
                    <td style={{ minWidth: 120 }}>
                      <div className="tiny">
                        {row.attempts_today}/{row.daily_limit || '∞'}{' '}
                        <span className="muted">({row.limit_source})</span>
                      </div>
                      <div className="progress">
                        <span style={{ width: `${pct(row.attempts_today, row.daily_limit)}%` }} />
                      </div>
                    </td>
                    <td>{row.remaining === null ? '∞' : row.remaining}</td>
                    <td className="tiny">
                      {row.consecutive_failures
                        ? `${row.consecutive_failures} in a row · ${row.last_error_kind ?? 'error'}`
                        : '—'}
                    </td>
                    <td className="tiny">{timeAgo(row.last_success_at)}</td>
                    <td className="tiny">{row.latency_ms_avg ? `${Math.round(row.latency_ms_avg)} ms` : '—'}</td>
                  </tr>
                ))}
                {providerRows.length === 0 && (
                  <tr>
                    <td colSpan={8} className="muted">
                      No provider health recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="muted tiny">
            Quotas reset at 00:00 UTC. The circuit opens after the configured number of consecutive failures and
            closes automatically after the cooldown, or on the first successful request.
          </div>
        </div>
      )}

      {tab === 'models' && (
        <div className="stack">
          <div className="card col">
            <div className="card-title">
              <h3>Model routing</h3>
              {data?.pinned ? <Badge tone="ok">pinned</Badge> : <Badge>auto by task</Badge>}
            </div>
            <div className="row wrap">
              <select
                className="select"
                style={{ maxWidth: 420 }}
                value={pin}
                onChange={(e) => savePin(e.target.value)}
                disabled={busy}
              >
                <option value="">Automatic (router picks per task)</option>
                {(data?.models ?? []).map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.id}
                  </option>
                ))}
              </select>
              <span className="tiny muted">Global pin applies to every project without its own pin.</span>
            </div>
            <div className="row wrap">
              <select
                className="select"
                style={{ maxWidth: 260 }}
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                disabled={busy || projects.length === 0}
              >
                <option value="">Select a project…</option>
                {projects.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
              <Badge tone={projectPin ? 'ok' : ''}>
                {projectPin ? `project pin: ${projectPin}` : 'project: automatic'}
              </Badge>
              {projectPin && (
                <button className="btn sm danger" onClick={() => saveProjectPin(null)} disabled={busy}>
                  Unpin project
                </button>
              )}
              <span className="tiny muted">A project pin wins over the global pin for that project only.</span>
            </div>
          </div>

          <div className="card scroll-x">
            <table className="table panel-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Provider</th>
                  <th>Context</th>
                  <th>Tools</th>
                  <th>Pin</th>
                </tr>
              </thead>
              <tbody>
                {(data?.models ?? []).map((model) => {
                  const provider = model.provider ?? model.id.split('/')[0]
                  const isProjectPin = projectPin === model.id
                  return (
                    <tr key={model.id}>
                      <td className="mono tiny">{model.id}</td>
                      <td className="tiny">{provider}</td>
                      <td>{model.context ? `${Math.round(model.context / 1000)}k` : '-'}</td>
                      <td>{model.tools ? <Badge tone="ok">yes</Badge> : <Badge tone="warn">unknown</Badge>}</td>
                      <td>
                        {isProjectPin ? (
                          <button className="btn sm danger" onClick={() => saveProjectPin(null)} disabled={busy}>
                            Unpin
                          </button>
                        ) : (
                          <button
                            className="btn sm"
                            onClick={() => saveProjectPin(model.id)}
                            disabled={busy || !projectId}
                            title={projectId ? 'Pin for the selected project' : 'Select a project first'}
                          >
                            Pin
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
                {(data?.models ?? []).length === 0 && (
                  <tr>
                    <td colSpan={5} className="muted">
                      No catalog cached yet. Use “Refresh catalog”, or set a pin manually.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'stats' && (
        <div className="stack">
          <div className="row wrap">
            <div className="tabs" style={{ marginBottom: 0, borderBottom: 0 }}>
              {WINDOWS.map(([value, label]) => (
                <button
                  key={label}
                  className={`tab ${hours === value ? 'active' : ''}`}
                  onClick={() => setHours(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <span className="grow" />
            <span className="tiny muted">Source: request journal, one row per HTTP attempt.</span>
          </div>

          <div className="grid cols-4">
            <Stat value={stats?.ok ?? 0} label="successful" />
            <Stat value={stats?.failed ?? 0} label="errors" />
            <Stat
              value={stats?.latency_ms.p95 != null ? `${Math.round(stats.latency_ms.p95)} ms` : '—'}
              label="p95 latency"
            />
            <Stat
              value={stats?.success_rate != null ? `${Math.round(stats.success_rate * 100)}%` : '—'}
              label="success rate"
            />
          </div>

          <div className="card scroll-x">
            <table className="table panel-table">
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Attempts</th>
                  <th>OK</th>
                  <th>Errors</th>
                  <th>Avg latency</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(stats?.by_provider ?? {}).map(([provider, row]) => (
                  <tr key={provider}>
                    <td className="mono tiny">{provider}</td>
                    <td>{row.attempts}</td>
                    <td>{row.ok}</td>
                    <td>{row.failed}</td>
                    <td>{row.latency_ms_avg != null ? `${Math.round(row.latency_ms_avg)} ms` : '—'}</td>
                  </tr>
                ))}
                {Object.keys(stats?.by_provider ?? {}).length === 0 && (
                  <tr>
                    <td colSpan={5} className="muted">
                      No requests recorded in this window.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="grid cols-2">
            <div className="card scroll-x">
              <h3>Top models</h3>
              <table className="table panel-table" style={{ minWidth: 420 }}>
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Attempts</th>
                    <th>Errors</th>
                    <th>Avg</th>
                  </tr>
                </thead>
                <tbody>
                  {(stats?.by_model ?? []).slice(0, 10).map((row) => (
                    <tr key={row.model}>
                      <td className="mono tiny">{row.model}</td>
                      <td>{row.attempts}</td>
                      <td>{row.failed}</td>
                      <td>{row.latency_ms_avg != null ? `${Math.round(row.latency_ms_avg)} ms` : '—'}</td>
                    </tr>
                  ))}
                  {(stats?.by_model ?? []).length === 0 && (
                    <tr>
                      <td colSpan={4} className="muted">
                        Nothing yet.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <div className="card col">
              <h3>Error kinds</h3>
              {Object.entries(stats?.error_kinds ?? {}).length === 0 ? (
                <div className="muted small">No errors in this window.</div>
              ) : (
                <div className="row wrap">
                  {Object.entries(stats?.error_kinds ?? {}).map(([kind, count]) => (
                    <Badge key={kind} tone="warn">
                      {kind}: {count}
                    </Badge>
                  ))}
                </div>
              )}
              <div className="tiny muted">Failover switches in this window: {stats?.failovers ?? 0}</div>
            </div>
          </div>
        </div>
      )}

      {tab === 'history' && (
        <div className="card scroll-x">
          <table className="table panel-table">
            <thead>
              <tr>
                <th>Task</th>
                <th>Kind</th>
                <th>Model</th>
                <th>Why</th>
                <th>Result</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {history.map((item) => (
                <tr key={`${item.run_id}-${item.task_id}-${item.at}`}>
                  <td className="tiny">
                    <div>{item.title ?? item.task_id}</div>
                    <div className="muted">{item.role ?? ''}</div>
                  </td>
                  <td className="tiny">{item.kind ?? '—'}</td>
                  <td className="mono tiny">{item.model ?? '—'}</td>
                  <td className="tiny" style={{ maxWidth: 320 }} title={item.reason ?? ''}>
                    {item.reason ?? '—'}
                  </td>
                  <td>
                    {item.ok === true ? (
                      <Badge tone="ok">ok</Badge>
                    ) : item.ok === false ? (
                      <Badge tone="err">failed</Badge>
                    ) : (
                      <Badge>running</Badge>
                    )}
                  </td>
                  <td className="tiny">{timeAgo(item.at)}</td>
                </tr>
              ))}
              {history.length === 0 && (
                <tr>
                  <td colSpan={6} className="muted">
                    No model selections recorded yet. Start a run and the router will explain every choice here.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'settings' && (
        <div className="stack">
          <div className="card col">
            <div className="card-title">
              <h3>Selection weights</h3>
              <div className="row">
                <button className="btn sm" onClick={resetWeights} disabled={busy}>
                  Reset to defaults
                </button>
                <button className="btn sm primary" onClick={saveWeights} disabled={busy || !weights}>
                  Save weights
                </button>
              </div>
            </div>
            <div className="muted small">
              Context multiplies a logarithmic 0–30 context score. Latency multiplies the latency penalty. Provider
              affinity adds or subtracts points for a task kind.
            </div>
            <div className="scroll-x">
              <table className="table panel-table">
                <thead>
                  <tr>
                    <th>Task kind</th>
                    <th>Context</th>
                    <th>Latency</th>
                  </tr>
                </thead>
                <tbody>
                  {KINDS.map((kind) => (
                    <tr key={kind}>
                      <td className="mono tiny">{kind}</td>
                      <td>
                        <NumInput
                          value={weights?.kinds?.[kind]?.context ?? 0}
                          onChange={(value) => setKindWeight(kind, 'context', value)}
                          min={0}
                          max={3}
                          step={0.05}
                          disabled={busy}
                        />
                      </td>
                      <td>
                        <NumInput
                          value={weights?.kinds?.[kind]?.latency ?? 0}
                          onChange={(value) => setKindWeight(kind, 'latency', value)}
                          min={0}
                          max={3}
                          step={0.05}
                          disabled={busy}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="scroll-x">
              <table className="table panel-table">
                <thead>
                  <tr>
                    <th>Provider affinity</th>
                    {PROVIDERS.map((provider) => (
                      <th key={provider}>{provider}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {KINDS.map((kind) => (
                    <tr key={kind}>
                      <td className="mono tiny">{kind}</td>
                      {PROVIDERS.map((provider) => (
                        <td key={provider}>
                          <NumInput
                            value={weights?.providers?.[kind]?.[provider] ?? 0}
                            onChange={(value) => setAffinity(kind, provider, value)}
                            min={-10}
                            max={10}
                            step={1}
                            disabled={busy}
                          />
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="grid cols-2">
            <div className="card col">
              <div className="card-title">
                <h3>Daily limits</h3>
                <button className="btn sm primary" onClick={saveLimits} disabled={busy}>
                  Save limits
                </button>
              </div>
              <div className="muted small">0 means unlimited. Applies to the provider gate, not to run budgets.</div>
              <div className="panel-grid">
                {PROVIDERS.map((provider) => (
                  <label key={provider} className="field">
                    <span className="label">{provider}</span>
                    <NumInput
                      value={limits[provider] ?? 0}
                      onChange={(value) => setLimits((current) => ({ ...current, [provider]: value }))}
                      min={0}
                      max={100000}
                      disabled={busy}
                    />
                  </label>
                ))}
              </div>
            </div>

            <div className="card col">
              <div className="card-title">
                <h3>Circuit breaker</h3>
                <button className="btn sm primary" onClick={saveCircuit} disabled={busy}>
                  Save circuit
                </button>
              </div>
              <div className="panel-grid">
                <label className="field">
                  <span className="label">failures in a row</span>
                  <NumInput
                    value={circuit.failure_threshold}
                    onChange={(value) => setCircuit((current) => ({ ...current, failure_threshold: value }))}
                    min={1}
                    max={20}
                    disabled={busy}
                  />
                </label>
                <label className="field">
                  <span className="label">cooldown, s</span>
                  <NumInput
                    value={circuit.cooldown_s}
                    onChange={(value) => setCircuit((current) => ({ ...current, cooldown_s: value }))}
                    min={5}
                    max={3600}
                    disabled={busy}
                  />
                </label>
                <label className="field">
                  <span className="label">max cooldown, s</span>
                  <NumInput
                    value={circuit.max_cooldown_s}
                    onChange={(value) => setCircuit((current) => ({ ...current, max_cooldown_s: value }))}
                    min={5}
                    max={86400}
                    disabled={busy}
                  />
                </label>
              </div>
              <div className="tiny muted">
                Saved limits and circuit settings are re-applied on server start. Defaults: 3 failures, 60 s, capped at
                900 s.
              </div>
            </div>
          </div>

          <div className="card col">
            <div className="card-title">
              <h3>Catalog</h3>
              <Badge tone="acc">{data?.source ?? '-'}</Badge>
            </div>
            <div className="muted small">
              The catalog is cached for 24 hours. Refreshing only fetches provider listings; it never sends a model
              request.
            </div>
            <div className="row wrap">
              <button className="btn" onClick={refreshCatalog} disabled={busy}>
                Refresh catalog now
              </button>
              <label className="row small">
                <input
                  type="checkbox"
                  checked={settings?.allow_catalog_fetch ?? true}
                  disabled={busy}
                  onChange={(event) =>
                    act(async () => {
                      await api.put('/api/settings', { allow_catalog_fetch: event.target.checked })
                      load()
                    }, event.target.checked ? 'catalog fetching enabled' : 'catalog fetching disabled')
                  }
                />
                allow automatic catalog fetching
              </label>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
