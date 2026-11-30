import { useEffect, useState } from 'react'
import { api } from '../api'
import { Badge, Empty } from '../components/ui'
import type { Agent } from '../types'

export default function Agents() {
  const [agents, setAgents] = useState<Agent[]>([])
  const [selected, setSelected] = useState<Agent | null>(null)

  useEffect(() => {
    api
      .get<{ agents: Agent[] }>('/api/agents')
      .then((d) => {
        setAgents(d.agents)
        setSelected(d.agents[0] ?? null)
      })
      .catch(() => undefined)
  }, [])

  return (
    <div className="stack">
      <div>
        <h1>Agents</h1>
        <div className="muted small">
          Ten specialists share one project workspace. Metrics come from real runs recorded by the engine.
        </div>
      </div>

      {agents.length === 0 ? (
        <Empty title="No agents" hint="The registry is empty." />
      ) : (
        <div className="grid cols-2">
          <div className="card">
            <table className="table">
              <thead>
                <tr>
                  <th>Agent</th>
                  <th>Role</th>
                  <th>Tasks</th>
                  <th>Success</th>
                </tr>
              </thead>
              <tbody>
                {agents.map((agent) => (
                  <tr
                    key={agent.name}
                    onClick={() => setSelected(agent)}
                    style={{ cursor: 'pointer' }}
                    className={selected?.name === agent.name ? 'active' : ''}
                  >
                    <td style={{ fontWeight: 600 }}>{agent.title}</td>
                    <td className="mono tiny">{agent.name}</td>
                    <td>{agent.metrics.tasks || '-'}</td>
                    <td>
                      {agent.metrics.success_rate === null ? (
                        <span className="muted">-</span>
                      ) : (
                        <Badge tone={agent.metrics.success_rate >= 80 ? 'ok' : agent.metrics.success_rate >= 50 ? 'warn' : 'err'}>
                          {agent.metrics.success_rate}%
                        </Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {selected && (
            <div className="card col">
              <div className="card-title">
                <h3>{selected.title}</h3>
                <Badge tone="acc">{selected.name}</Badge>
              </div>
              <div className="kv">
                <span className="k">Tasks</span>
                <span>
                  {selected.metrics.tasks} ({selected.metrics.ok} ok / {selected.metrics.failed} failed)
                </span>
                <span className="k">Avg steps</span>
                <span>{selected.metrics.avg_steps ?? '-'}</span>
                <span className="k">Max steps</span>
                <span>{selected.max_steps}</span>
                <span className="k">Outputs</span>
                <span>{selected.outputs || '-'}</span>
                <span className="k">Write permission</span>
                <span>{selected.permissions.can_write ? 'allowed' : 'read-only'}</span>
                <span className="k">Model hints</span>
                <span className="mono tiny">{selected.model_hints.join(', ') || '-'}</span>
              </div>
              <div>
                <div className="label">Tools</div>
                <div className="row wrap">
                  {selected.tools.map((tool) => (
                    <span key={tool} className="badge tiny mono">
                      {tool}
                    </span>
                  ))}
                </div>
              </div>
              {Object.keys(selected.metrics.models).length > 0 && (
                <div>
                  <div className="label">Models used</div>
                  <div className="row wrap">
                    {Object.entries(selected.metrics.models).map(([model, count]) => (
                      <span key={model} className="badge tiny mono">
                        {model} x{count}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
