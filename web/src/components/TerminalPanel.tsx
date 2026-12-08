import { useEffect, useRef, useState } from 'react'
import { api, stream } from '../api'
import { Badge, Empty } from './ui'

export default function TerminalPanel({ projectId }: { projectId: string }) {
  const [command, setCommand] = useState('python -m pytest -q')
  const [lines, setLines] = useState<string[]>([])
  const [running, setRunning] = useState(false)
  const [exitCode, setExitCode] = useState<number | null>(null)
  const [blocked, setBlocked] = useState('')
  const [disabled, setDisabled] = useState('')
  const handle = useRef<{ close: () => void } | null>(null)

  useEffect(() => {
    api
      .get<{ terminal: { enabled: boolean; reason?: string | null } }>(`/api/projects/${projectId}/terminal`)
      .then((data) => setDisabled(data.terminal.enabled ? '' : data.terminal.reason || 'local terminal is disabled'))
      .catch(() => undefined)
  }, [projectId])

  const run = () => {
    if (!command.trim() || running) return
    setLines([])
    setBlocked('')
    setExitCode(null)
    setRunning(true)
    handle.current = stream(
      `/api/projects/${projectId}/terminal/stream`,
      (event) => {
        const type = String(event.type)
        if (type === 'output') setLines((prev) => [...prev, String(event.line)])
        else if (type === 'start') setLines((prev) => [...prev, `$ ${(event.argv as string[]).join(' ')}`])
        else if (type === 'error') {
          setBlocked(String(event.message))
          setLines((prev) => [...prev, `[error] ${String(event.message)}`])
        } else if (type === 'exit') {
          setExitCode(event.exit_code === null ? null : Number(event.exit_code))
          setRunning(false)
        }
      },
      {
        method: 'POST',
        body: { command },
        onError: (err) => {
          setBlocked(err.message)
          setRunning(false)
        },
        onDone: () => setRunning(false),
      },
    )
  }

  const stop = async () => {
    handle.current?.close()
    await api.post(`/api/projects/${projectId}/terminal/stop`).catch(() => undefined)
    setRunning(false)
  }

  return (
    <div className="term-shell">
      <div className="row">
        <input
          className="input mono"
          value={command}
          onChange={(e) => setCommand(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') run()
          }}
          placeholder="python -m pytest -q"
          aria-label="terminal command"
        />
        <button className="btn primary" onClick={run} disabled={running || Boolean(disabled)}>
          {running ? 'Running' : 'Run'}
        </button>
        <button className="btn danger" onClick={stop} disabled={!running}>
          Stop
        </button>
      </div>
      <div className="row small muted">
        <span>bubblewrap namespaces, workspace-only filesystem, cleared environment</span>
        <span className="grow" />
        {exitCode !== null && <Badge tone={exitCode === 0 ? 'ok' : 'err'}>exit {exitCode}</Badge>}
      </div>
      {disabled && <div className="badge warn">{disabled}</div>}
      {blocked && <div className="badge err">{blocked}</div>}
      <div className="term-out">
        {lines.length === 0 ? (
          <span className="muted">Output appears here. Try: python -c "print('hello')"</span>
        ) : (
          lines.map((line, index) => <div key={index}>{line || ' '}</div>)
        )}
      </div>
      {lines.length === 0 && !running && <Empty title="" hint="" />}
    </div>
  )
}
