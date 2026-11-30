import type { Run, RunEvent } from '../types'
import { Badge, statusTone } from './ui'

type TaskState = {
  id: string
  title: string
  role: string
  status: 'pending' | 'running' | 'done' | 'failed'
  agent?: string
  model?: string
  summary?: string
  verification?: { ok: boolean; unverified?: boolean; checks?: { name: string; ok: boolean; detail: string }[] }
}

export function tasksFromEvents(events: RunEvent[]): TaskState[] {
  const order: string[] = []
  const map: Record<string, TaskState> = {}
  for (const event of events) {
    if (event.kind === 'plan') {
      for (const task of (event.tasks as { id: string; title: string; role: string }[]) ?? []) {
        if (!map[task.id]) {
          map[task.id] = { id: task.id, title: task.title, role: task.role, status: 'pending' }
          order.push(task.id)
        }
      }
    } else if (event.kind === 'task_started') {
      const id = String(event.task_id)
      if (!map[id]) {
        map[id] = { id, title: String(event.title ?? 'task'), role: String(event.role ?? ''), status: 'pending' }
        order.push(id)
      }
      map[id].status = 'running'
      map[id].agent = String(event.agent ?? '')
      map[id].model = String(event.model ?? '')
    } else if (event.kind === 'task_finished') {
      const id = String(event.task_id)
      if (!map[id]) return []
      map[id].status = event.ok ? 'done' : 'failed'
      map[id].agent = String(event.agent ?? map[id].agent ?? '')
      map[id].model = String(event.model ?? map[id].model ?? '')
      map[id].summary = String(event.summary ?? '')
      if (event.verification) {
        map[id].verification = event.verification as TaskState['verification']
      }
    }
  }
  return order.map((id) => map[id]).filter(Boolean)
}

export default function RunMonitor({
  run,
  events,
  onStop,
  onResume,
  onRetry,
}: {
  run: Run | null
  events: RunEvent[]
  onStop: () => void
  onResume: () => void
  onRetry: () => void
}) {
  const tasks = tasksFromEvents(events)
  const done = tasks.filter((t) => t.status === 'done').length
  const failed = tasks.filter((t) => t.status === 'failed').length
  const running = tasks.find((t) => t.status === 'running')
  const finished = events.find((e) => e.kind === 'run_finished')
  const active = run ? ['queued', 'running', 'stopping'].includes(run.status) : false
  const percent = tasks.length ? Math.round(((done + failed) / tasks.length) * 100) : 0

  const alerts = events.filter((e) => e.kind === 'alert' || e.kind === 'stopping' || e.kind === 'run_status')

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="card-title" style={{ marginBottom: 0 }}>
        <div className="row">
          <h3>Execution</h3>
          {run && <Badge tone={statusTone(run.status)}>{run.status}</Badge>}
          {active && <span className="badge acc pulse">live</span>}
        </div>
        <div className="row">
          {active && (
            <button className="btn danger sm" onClick={onStop}>
              Stop
            </button>
          )}
          {!active && run && (
            <>
              <button className="btn sm" onClick={onRetry}>
                Retry failed
              </button>
              <button className="btn sm" onClick={onResume}>
                Resume
              </button>
            </>
          )}
        </div>
      </div>

      <div className="progress">
        <span style={{ width: `${percent}%` }} />
      </div>
      <div className="row small muted" style={{ justifyContent: 'space-between' }}>
        <span>
          {done}/{tasks.length} tasks · {failed} failed
        </span>
        <span>{run ? `${run.requests} requests · $${run.cost_usd.toFixed(4)}` : 'no run yet'}</span>
      </div>

      {running && (
        <div className="card tight" style={{ background: 'var(--bg-soft)' }}>
          <div className="tiny muted">current task · {running.agent}</div>
          <div style={{ fontWeight: 600 }}>{running.title}</div>
          <div className="tiny mono muted">{running.model}</div>
        </div>
      )}

      <div className="task-list">
        {tasks.map((task) => (
          <div key={task.id} className={`task ${task.status}`}>
            <span style={{ fontSize: 13 }}>
              {task.status === 'done' ? '\u2713' : task.status === 'failed' ? '\u2715' : task.status === 'running' ? '\u25CB' : '\u25E6'}
            </span>
            <div className="grow">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <span style={{ fontWeight: 550 }}>{task.title}</span>
                <span className="role">{task.role}</span>
              </div>
              {task.agent && (
                <div className="tiny muted mono">
                  {task.agent}
                  {task.model ? ` · ${task.model}` : ''}
                </div>
              )}
              {task.verification && (
                <div className="tiny" style={{ marginTop: 4 }}>
                  {task.verification.unverified ? (
                    <span className="badge warn tiny">unverified</span>
                  ) : task.verification.ok ? (
                    <span className="badge ok tiny">
                      {task.verification.checks?.length ?? 0} checks passed
                    </span>
                  ) : (
                    <span className="badge err tiny">verification failed</span>
                  )}
                </div>
              )}
              {task.summary && (
                <div className="tiny muted" style={{ marginTop: 4, whiteSpace: 'pre-wrap' }}>
                  {task.summary.slice(0, 220)}
                </div>
              )}
            </div>
          </div>
        ))}
        {tasks.length === 0 && <div className="muted small">The plan appears here once the run starts.</div>}
      </div>

      {run?.error && (
        <div className="card tight errbox">
          <div className="tiny muted">run stopped with an error</div>
          <div className="small">{run.error}</div>
          {run.report?.halted && <div className="tiny muted">halted: {run.report.halted}</div>}
        </div>
      )}

      {finished && (
        <div className={`badge ${finished.ok ? 'ok' : 'err'}`}>
          run finished · {String(finished.requests ?? 0)} requests · ${Number(finished.cost_usd ?? 0).toFixed(4)}
        </div>
      )}

      {alerts.length > 0 && (
        <div className="log">
          {alerts.slice(-12).map((alert, index) => (
            <div key={index} className="log-line">
              {alert.kind === 'alert'
                ? `[${String(alert.action)}] ${String(alert.reason ?? '')}`
                : alert.kind === 'run_status'
                  ? `[status] ${String(alert.status)}${alert.error ? ` — ${String(alert.error)}` : ''}`
                  : `[stop] ${String(alert.message ?? '')}`}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
