import { useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { Badge, useToast } from './ui'

type PreviewInfo = { alive: boolean; port: number; command: string; url: string }

export default function PreviewPanel({ projectId }: { projectId: string }) {
  const [info, setInfo] = useState<PreviewInfo | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [nonce, setNonce] = useState(Date.now())
  const [command, setCommand] = useState('')
  const toast = useToast()

  const load = async () => {
    try {
      const data = await api.get<{ preview: PreviewInfo | null }>(`/api/projects/${projectId}/preview`)
      setInfo(data.preview)
    } catch {
      setInfo(null)
    }
  }

  useEffect(() => {
    load()
    const timer = window.setInterval(load, 5000)
    return () => window.clearInterval(timer)
  }, [projectId])

  const start = async () => {
    setBusy(true)
    setError('')
    try {
      const data = await api.post<{ preview: PreviewInfo }>(`/api/projects/${projectId}/preview/start`, {
        command: command.trim() || null,
      })
      setInfo(data.preview)
      setNonce(Date.now())
      toast.push('ok', `preview started on port ${data.preview.port}`)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'preview failed to start')
    } finally {
      setBusy(false)
    }
  }

  const stop = async () => {
    await api.post(`/api/projects/${projectId}/preview/stop`).catch(() => undefined)
    setInfo(null)
  }

  return (
    <div className="col">
      <div className="row wrap">
        <input
          className="input mono"
          style={{ maxWidth: 420 }}
          value={command}
          placeholder="optional command, default: python -m http.server"
          onChange={(e) => setCommand(e.target.value)}
        />
        <button className="btn primary" onClick={start} disabled={busy}>
          {info?.alive ? 'Restart' : 'Start preview'}
        </button>
        <button className="btn danger" onClick={stop} disabled={!info}>
          Stop
        </button>
        <button className="btn ghost" onClick={() => setNonce(Date.now())}>
          Refresh
        </button>
        {info?.alive && <Badge tone="ok">pid {info.port}</Badge>}
      </div>
      {error && <div className="badge err">{error}</div>}
      {info?.alive ? (
        <iframe
          key={nonce}
          className="preview-frame"
          src={`/api/projects/${projectId}/preview/?_=${nonce}`}
          title="live preview"
          sandbox="allow-scripts allow-same-origin allow-forms allow-modals"
        />
      ) : (
        <div className="empty">
          <div style={{ fontWeight: 600, marginBottom: 4 }}>No preview server</div>
          <div className="small">
            Start a server to see the generated site. Static HTML works out of the box; other stacks can
            pass their own command.
          </div>
        </div>
      )}
    </div>
  )
}
