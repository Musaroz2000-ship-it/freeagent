import { useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { Badge, Empty, Modal, statusTone, timeAgo, useToast } from '../components/ui'
import type { Project } from '../types'

export default function Projects({ onOpen, refreshKey }: { onOpen: (path: string) => void; refreshKey: number }) {
  const [projects, setProjects] = useState<Project[]>([])
  const [query, setQuery] = useState('')
  const [target, setTarget] = useState<Project | null>(null)
  const toast = useToast()

  const load = () =>
    api
      .get<{ projects: Project[] }>('/api/projects')
      .then((d) => setProjects(d.projects))
      .catch(() => undefined)

  useEffect(() => {
    load()
  }, [refreshKey])

  const remove = async () => {
    if (!target) return
    try {
      await api.del(`/api/projects/${target.id}`, { confirm: true })
      toast.push('ok', `deleted ${target.name}`)
      setTarget(null)
      load()
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'delete failed')
    }
  }

  const filtered = projects.filter(
    (p) =>
      p.name.toLowerCase().includes(query.toLowerCase()) ||
      (p.goal || '').toLowerCase().includes(query.toLowerCase()),
  )

  return (
    <div className="stack">
      <div className="row wrap">
        <h1>My Projects</h1>
        <span className="grow" />
        <input
          className="input"
          style={{ maxWidth: 260 }}
          placeholder="Search projects"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button className="btn primary" onClick={() => onOpen('#/new')}>
          New project
        </button>
      </div>

      {filtered.length === 0 ? (
        <Empty title="Nothing here yet" hint="Create a project to start building." />
      ) : (
        <div className="grid cols-3">
          {filtered.map((project) => (
            <div key={project.id} className="card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <h3 style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{project.name}</h3>
                <Badge tone={statusTone(project.latest_run?.status ?? project.status)}>
                  {project.latest_run?.status ?? project.status}
                </Badge>
              </div>
              <div className="small muted" style={{ minHeight: 36 }}>
                {(project.goal || 'No description yet.').slice(0, 140)}
              </div>
              <div className="tiny muted">
                updated {timeAgo(project.updated_at)}
                {project.latest_run ? ` - ${project.latest_run.requests} requests` : ''}
              </div>
              <div className="row">
                <button className="btn primary sm" onClick={() => onOpen(`#/p/${project.id}`)}>
                  Open
                </button>
                <button className="btn danger sm" onClick={() => setTarget(project)}>
                  Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={target !== null} title="Delete project" onClose={() => setTarget(null)}>
        <div className="col">
          <p className="small">
            Deleting <strong>{target?.name}</strong> moves its workspace to trash on the server. This cannot be
            undone from the UI.
          </p>
          <div className="row">
            <button className="btn danger" onClick={remove}>
              Delete project
            </button>
            <button className="btn ghost" onClick={() => setTarget(null)}>
              Cancel
            </button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
