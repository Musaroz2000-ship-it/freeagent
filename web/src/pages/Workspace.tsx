import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, stream, type StreamHandle } from '../api'
import ChatPanel from '../components/ChatPanel'
import FileBrowser from '../components/FileBrowser'
import PreviewPanel from '../components/PreviewPanel'
import RunMonitor from '../components/RunMonitor'
import TerminalPanel from '../components/TerminalPanel'
import { Badge, statusTone, useToast } from '../components/ui'
import type { Message, Project, Run, RunEvent, RunSummary } from '../types'

type Tab = 'files' | 'terminal' | 'preview' | 'diff'

export default function Workspace({ projectId }: { projectId: string }) {
  const [project, setProject] = useState<Project | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [run, setRun] = useState<Run | null>(null)
  const [events, setEvents] = useState<RunEvent[]>([])
  const [tab, setTab] = useState<Tab>('files')
  const [busy, setBusy] = useState(false)
  const [diff, setDiff] = useState<{ is_repo: boolean; diff: string; status: string } | null>(null)
  const [filesKey, setFilesKey] = useState(0)
  const [history, setHistory] = useState<RunSummary[]>([])
  const handle = useRef<StreamHandle | null>(null)
  const toast = useToast()

  const attach = useCallback((runId: string) => {
    handle.current?.close()
    handle.current = stream(`/api/runs/${runId}/events`, (event) => {
      setEvents((prev) => (prev.some((e) => e.seq === event.seq) ? prev : [...prev, event as RunEvent]))
      const terminal = ['done', 'failed', 'stopped', 'interrupted']
      if (event.kind === 'run_status' && terminal.includes(String(event.status))) {
        window.setTimeout(() => {
          api.get<{ run: Run }>(`/api/runs/${runId}`).then((d) => setRun(d.run)).catch(() => undefined)
          api
            .get<{ messages: Message[] }>(`/api/projects/${projectId}/messages`)
            .then((d) => setMessages(d.messages))
            .catch(() => undefined)
          api
            .get<{ runs: RunSummary[] }>(`/api/projects/${projectId}/runs?limit=20`)
            .then((d) => setHistory(d.runs))
            .catch(() => undefined)
          setFilesKey((n) => n + 1)
        }, 300)
      }
    })
  }, [projectId])

  const refresh = useCallback(async () => {
    try {
      const data = await api.get<{ project: Project }>(`/api/projects/${projectId}`)
      setProject(data.project)
      const [messagesData, runsData] = await Promise.all([
        api.get<{ messages: Message[] }>(`/api/projects/${projectId}/messages`),
        api.get<{ runs: RunSummary[] }>(`/api/projects/${projectId}/runs?limit=20`),
      ])
      setMessages(messagesData.messages)
      setHistory(runsData.runs)
      if (data.project.latest_run) {
        const latest = data.project.latest_run
        setRun(latest)
        if (['queued', 'running', 'stopping'].includes(latest.status)) {
          attach(latest.id)
        } else if (events.length === 0) {
          const log = await api.get<RunEvent[]>(`/api/runs/${latest.id}/log`)
          setEvents(log)
        }
      }
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot load project')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId])

  useEffect(() => {
    refresh()
    return () => handle.current?.close()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId])

  const send = async (text: string) => {
    setBusy(true)
    setEvents([])
    try {
      const data = await api.post<{ run_id: string }>(`/api/projects/${projectId}/runs`, { goal: text })
      setMessages((prev) => [
        ...prev,
        { id: Date.now(), role: 'user', body: text, created_at: Date.now() / 1000 },
      ])
      attach(data.run_id)
      window.setTimeout(refresh, 500)
      toast.push('ok', 'run started')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'could not start the run')
    } finally {
      setBusy(false)
    }
  }

  const startVariant = async (suffix: 'resume' | 'retry') => {
    try {
      const data = await api.post<{ run_id: string }>(`/api/projects/${projectId}/${suffix}`, {})
      setEvents([])
      attach(data.run_id)
      window.setTimeout(refresh, 500)
      toast.push('ok', suffix === 'resume' ? 'resuming' : 'retrying failed tasks')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : `${suffix} failed`)
    }
  }

  const openRun = async (runId: string) => {
    handle.current?.close()
    try {
      const [detail, log] = await Promise.all([
        api.get<{ run: Run }>(`/api/runs/${runId}`),
        api.get<RunEvent[]>(`/api/runs/${runId}/log`),
      ])
      setRun(detail.run)
      setEvents(log)
      if (['queued', 'running', 'stopping'].includes(detail.run.status)) attach(runId)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot load this run')
    }
  }

  const stop = async () => {
    if (!run) return
    try {
      await api.post(`/api/runs/${run.id}/stop`)
      toast.push('ok', 'stop requested')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'stop failed')
    }
  }

  const loadDiff = async () => {
    try {
      setDiff(await api.get<{ is_repo: boolean; diff: string; status: string }>(`/api/projects/${projectId}/diff`))
    } catch {
      setDiff(null)
    }
  }

  useEffect(() => {
    if (tab === 'files') setFilesKey((n) => n + 1)
    if (tab === 'diff') loadDiff()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab])

  const running = run ? ['queued', 'running', 'stopping'].includes(run.status) : false

  return (
    <div className="stack">
      <div className="row wrap">
        <h1>{project?.name ?? 'Project'}</h1>
        {run && <Badge tone={statusTone(run.status)}>{run.status}</Badge>}
        {running && <span className="badge acc pulse">live</span>}
        <span className="grow" />
        <span className="mono tiny muted hide-mobile">{project?.workspace}</span>
      </div>

      <div className="workspace">
        <div className="col">
          <div className="card workpanel">
            <div className="card-title">
              <h3>AI workspace</h3>
              <span className="tiny muted">free models only</span>
            </div>
            <ChatPanel
              messages={messages}
              busy={busy}
              disabled={running}
              placeholder={running ? 'A run is active - stop it or wait for it to finish' : 'Describe the product to build...'}
              onSend={send}
            />
          </div>
          <div className="card">
            <div className="card-title">
              <h3>Task history</h3>
              <span className="tiny muted">{history.length} runs</span>
            </div>
            <div className="history">
              {history.length === 0 && <div className="muted small">No runs yet. Send a task above.</div>}
              {history.map((item) => (
                <button
                  key={item.id}
                  className={`history-item ${run?.id === item.id ? 'active' : ''}`}
                  onClick={() => openRun(item.id)}
                  title={item.error ?? item.goal}
                >
                  <Badge tone={statusTone(item.status)}>{item.status}</Badge>
                  <span className="grow ellipsis">{item.goal}</span>
                  <span className="tiny muted mono">{item.requests}r</span>
                </button>
              ))}
            </div>
          </div>
          <div className="card">
            <RunMonitor
              run={run}
              events={events}
              onStop={stop}
              onResume={() => startVariant('resume')}
              onRetry={() => startVariant('retry')}
            />
          </div>
        </div>

        <div className="card">
          <div className="tabs">
            {(['files', 'terminal', 'preview', 'diff'] as Tab[]).map((name) => (
              <button key={name} className={`tab ${tab === name ? 'active' : ''}`} onClick={() => setTab(name)}>
                {name === 'files' ? 'Files & Editor' : name === 'terminal' ? 'Terminal' : name === 'preview' ? 'Preview' : 'Git diff'}
              </button>
            ))}
          </div>
          {tab === 'files' && <FileBrowser projectId={projectId} refreshKey={filesKey} />}
          {tab === 'terminal' && <TerminalPanel projectId={projectId} />}
          {tab === 'preview' && <PreviewPanel projectId={projectId} />}
          {tab === 'diff' && (
            <div className="col">
              {diff === null ? (
                <div className="muted small">Loading diff...</div>
              ) : !diff.is_repo ? (
                <div className="empty">
                  <div style={{ fontWeight: 600 }}>Not a git repository</div>
                  <div className="small">Run `git init` in the terminal to start tracking changes.</div>
                </div>
              ) : (
                <>
                  <div className="row">
                    <Badge tone="acc">git status</Badge>
                    <button className="btn ghost sm" onClick={loadDiff}>
                      Refresh
                    </button>
                  </div>
                  <pre className="log" style={{ maxHeight: 160 }}>{diff.status || 'clean'}</pre>
                  <pre className="log" style={{ maxHeight: 420 }}>{diff.diff || 'no unstaged changes'}</pre>
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
