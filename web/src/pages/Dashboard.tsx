import { useEffect, useState } from 'react'
import { api } from '../api'
import { Badge, Empty, statusTone, timeAgo } from '../components/ui'
import type { Project } from '../types'

type Usage = { today: { runs: number; requests: number; cost_usd: number }; active_runs: number; max_global_runs: number }
type Budget = { today: { requests: number; cost_usd: number }; limits: Record<string, number>; active_runs: number }

export default function Dashboard({ onOpen, refreshKey }: { onOpen: (path: string) => void; refreshKey: number }) {
  const [projects, setProjects] = useState<Project[]>([])
  const [usage, setUsage] = useState<Usage | null>(null)
  const [budget, setBudget] = useState<Budget | null>(null)

  useEffect(() => {
    api.get<{ projects: Project[] }>('/api/projects').then((d) => setProjects(d.projects)).catch(() => undefined)
    api.get<Usage>('/api/usage').then(setUsage).catch(() => undefined)
    api.get<Budget>('/api/models/budget').then(setBudget).catch(() => undefined)
  }, [refreshKey])

  return (
    <div className="stack">
      <div className="row wrap">
        <div>
          <h1>Dashboard</h1>
          <div className="muted small">Autonomous multi-agent development on free models.</div>
        </div>
        <span className="grow" />
        <button className="btn primary" onClick={() => onOpen('#/new')}>
          New project
        </button>
      </div>

      <div className="grid cols-4">
        {[
          { value: String(projects.length), label: 'projects' },
          { value: String(usage?.today.runs ?? 0), label: 'runs today' },
          { value: String(usage?.today.requests ?? 0), label: 'model requests today' },
          { value: `$${(usage?.today.cost_usd ?? 0).toFixed(4)}`, label: 'spend (free tier)' },
        ].map((item) => (
          <div key={item.label} className="card">
            <div className="stat">
              <span className="stat-value">{item.value}</span>
              <span className="stat-label">{item.label}</span>
            </div>
          </div>
        ))}
      </div>

      <div className="grid cols-2">
        <div className="card">
          <div className="card-title">
            <h3>Recent projects</h3>
            <button className="btn ghost sm" onClick={() => onOpen('#/projects')}>
              View all
            </button>
          </div>
          {projects.length === 0 ? (
            <Empty title="No projects yet" hint="Create one and describe what to build." />
          ) : (
            <div className="col">
              {projects.slice(0, 5).map((project) => (
                <div key={project.id} className="row" style={{ justifyContent: 'space-between' }}>
                  <div className="grow" style={{ minWidth: 0 }}>
                    <button className="nav-item" style={{ padding: 0 }} onClick={() => onOpen(`#/p/${project.id}`)}>
                      <span style={{ fontWeight: 600 }}>{project.name}</span>
                    </button>
                    <div className="tiny muted">{timeAgo(project.updated_at)}</div>
                  </div>
                  <Badge tone={statusTone(project.latest_run?.status ?? project.status)}>
                    {project.latest_run?.status ?? project.status}
                  </Badge>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-title">
            <h3>Resource guard</h3>
            <Badge tone={budget?.active_runs ? 'acc' : ''}>{budget?.active_runs ?? 0} active</Badge>
          </div>
          <div className="kv">
            <span className="k">Requests per run</span>
            <span>{budget?.limits.max_requests_per_run ?? '-'}</span>
            <span className="k">Wall clock per run</span>
            <span>{budget ? Math.round((budget.limits.max_seconds_per_run ?? 0) / 60) : '-'} min</span>
            <span className="k">Concurrent runs</span>
            <span>{budget?.limits.max_global_runs ?? '-'}</span>
            <span className="k">Steps per task</span>
            <span>{budget?.limits.max_steps_per_task ?? '-'}</span>
            <span className="k">Requests today</span>
            <span>{budget?.today.requests ?? 0}</span>
            <span className="k">Cost today</span>
            <span>${(budget?.today.cost_usd ?? 0).toFixed(4)}</span>
          </div>
          <div className="tiny muted" style={{ marginTop: 10 }}>
            Runs stop before exceeding the budget. Only :free OpenRouter models can be selected.
          </div>
        </div>
      </div>
    </div>
  )
}
