import { useState } from 'react'
import { api, ApiError } from '../api'
import { Badge, useToast } from '../components/ui'
import type { Project } from '../types'

type PlanTask = { title: string; role: string; acceptance: string[]; depends_on: string[] }

export default function NewProject({ onOpen, onCreated }: { onOpen: (path: string) => void; onCreated: () => void }) {
  const [name, setName] = useState('')
  const [goal, setGoal] = useState('')
  const [plan, setPlan] = useState<PlanTask[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [startNow, setStartNow] = useState(true)
  const [research, setResearch] = useState(true)
  const [security, setSecurity] = useState(true)
  const toast = useToast()

  const preview = async () => {
    if (!goal.trim()) {
      toast.push('err', 'describe the product first')
      return
    }
    setBusy(true)
    try {
      const data = await api.post<{ plan: PlanTask[] }>('/api/plan', { goal, research, security })
      setPlan(data.plan)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot plan')
    } finally {
      setBusy(false)
    }
  }

  const create = async () => {
    if (!name.trim()) {
      toast.push('err', 'give the project a name')
      return
    }
    setBusy(true)
    try {
      const created = await api.post<{ project: Project }>('/api/projects', {
        name,
        goal,
        config: { research, security },
      })
      onCreated()
      if (startNow && goal.trim()) {
        await api.post(`/api/projects/${created.project.id}/runs`, { goal })
        toast.push('ok', 'project created and run started')
      } else {
        toast.push('ok', 'project created')
      }
      onOpen(`#/p/${created.project.id}`)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'could not create the project')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="stack">
      <div>
        <h1>New project</h1>
        <div className="muted small">Describe the product in plain language. Free-Ares plans, builds and verifies it.</div>
      </div>

      <div className="grid cols-2">
        <div className="card col">
          <div className="field">
            <label className="label" htmlFor="name">
              Project name
            </label>
            <input
              id="name"
              className="input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Online store"
            />
          </div>
          <div className="field">
            <label className="label" htmlFor="goal">
              What should be built?
            </label>
            <textarea
              id="goal"
              className="textarea"
              style={{ minHeight: 140 }}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="Create a complete online store with product categories, shopping cart, authentication and admin dashboard."
            />
          </div>
          <div className="row wrap small">
            <label className="row">
              <input type="checkbox" checked={research} onChange={(e) => setResearch(e.target.checked)} />
              include research stage
            </label>
            <label className="row">
              <input type="checkbox" checked={security} onChange={(e) => setSecurity(e.target.checked)} />
              include security review
            </label>
            <label className="row">
              <input type="checkbox" checked={startNow} onChange={(e) => setStartNow(e.target.checked)} />
              start building immediately
            </label>
          </div>
          <div className="row">
            <button className="btn primary" onClick={create} disabled={busy}>
              {busy ? 'Working...' : startNow ? 'Create and build' : 'Create project'}
            </button>
            <button className="btn ghost" onClick={preview} disabled={busy || !goal.trim()}>
              Preview plan
            </button>
          </div>
        </div>

        <div className="card">
          <div className="card-title">
            <h3>Planned workflow</h3>
            {plan && <Badge tone="acc">{plan.length} tasks</Badge>}
          </div>
          {!plan ? (
            <div className="muted small">
              The plan is deterministic and costs no model requests. Press "Preview plan" or create the project.
            </div>
          ) : (
            <div className="task-list">
              {plan.map((task, index) => (
                <div key={index} className="task">
                  <span className="tiny muted">{index + 1}.</span>
                  <div className="grow">
                    <div className="row" style={{ justifyContent: 'space-between' }}>
                      <span style={{ fontWeight: 550 }}>{task.title}</span>
                      <span className="role">{task.role}</span>
                    </div>
                    {task.acceptance.length > 0 && (
                      <div className="tiny muted mono">checks: {task.acceptance.join(', ')}</div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
