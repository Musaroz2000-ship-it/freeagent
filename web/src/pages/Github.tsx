import { useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { Badge, Empty, useToast } from '../components/ui'

type GhStatus = { connected: boolean; mode: string; user: { login: string } | null; error?: string }
type Repo = { full_name: string; private: boolean; default_branch?: string; html_url?: string }
type Entry = { path: string; type: string; size?: number }
type Commit = { sha: string; message: string; author?: string; date?: string }

export default function Github() {
  const [status, setStatus] = useState<GhStatus | null>(null)
  const [repos, setRepos] = useState<Repo[]>([])
  const [repo, setRepo] = useState('')
  const [entries, setEntries] = useState<Entry[]>([])
  const [branches, setBranches] = useState<string[]>([])
  const [commits, setCommits] = useState<Commit[]>([])
  const [file, setFile] = useState<{ path: string; content: string; sha?: string } | null>(null)
  const [diff, setDiff] = useState<{ files: { filename: string; status: string; patch: string }[] } | null>(null)
  const [base, setBase] = useState('')
  const [head, setHead] = useState('')
  const [message, setMessage] = useState('')
  const [branch, setBranch] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const toast = useToast()

  useEffect(() => {
    api.get<GhStatus>('/api/github/status').then(setStatus).catch(() => setStatus({ connected: false, mode: 'read', user: null }))
  }, [])

  const loadRepos = async () => {
    try {
      const data = await api.get<{ repos: Repo[] }>('/api/github/repos')
      setRepos(data.repos)
      if (data.repos.length > 0) selectRepo(data.repos[0].full_name)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot list repositories')
    }
  }

  const selectRepo = async (name: string) => {
    setRepo(name)
    setFile(null)
    setDiff(null)
    try {
      const [tree, branchData, commitData] = await Promise.all([
        api.get<{ entries: Entry[] }>(`/api/github/repos/${name}/tree?recursive=true`),
        api.get<{ branches: string[] }>(`/api/github/repos/${name}/branches`),
        api.get<{ commits: Commit[] }>(`/api/github/repos/${name}/commits?limit=15`),
      ])
      setEntries(tree.entries.filter((e) => e.type === 'blob'))
      setBranches(branchData.branches)
      setCommits(commitData.commits)
      setBase(branchData.branches[0] ?? '')
      setHead(branchData.branches[Math.min(1, branchData.branches.length - 1)] ?? '')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot read repository')
    }
  }

  const openFile = async (path: string) => {
    try {
      const data = await api.get<{ path: string; content: string; sha?: string }>(
        `/api/github/repos/${repo}/file?path=${encodeURIComponent(path)}`,
      )
      setFile(data)
      setMessage(`Update ${path}`)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot read file')
    }
  }

  const loadDiff = async () => {
    if (!base || !head) return
    try {
      const data = await api.get<{ files: { filename: string; status: string; patch: string }[] }>(
        `/api/github/repos/${repo}/diff?base=${encodeURIComponent(base)}&head=${encodeURIComponent(head)}`,
      )
      setDiff(data)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'diff failed')
    }
  }

  const commit = async () => {
    if (!file || !confirm) return
    setBusy(true)
    try {
      await api.post(`/api/github/repos/${repo}/commit`, {
        path: file.path,
        content: file.content,
        message: message || `Update ${file.path}`,
        branch: branch || null,
        overwrite: true,
        confirm: true,
      })
      toast.push('ok', 'commit created on GitHub')
      await selectRepo(repo)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'commit failed')
    } finally {
      setBusy(false)
    }
  }

  if (!status) return <div className="muted small">Checking GitHub connection...</div>

  if (!status.connected) {
    return (
      <div className="stack">
        <h1>GitHub</h1>
        <div className="card col">
          <Badge tone="warn">not connected</Badge>
          <p className="small">
            Set <span className="mono">GITHUB_TOKEN</span> in the server environment and restart Free-Ares. The
            token is used only server-side; the browser never sees it.
          </p>
          {status.error && <div className="badge err">{status.error}</div>}
          <div className="tiny muted">
            Default mode is read-only. Writes require an explicit mode change in Settings and confirm=true on
            every request.
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="stack">
      <div className="row wrap">
        <div>
          <h1>GitHub</h1>
          <div className="muted small">
            connected as <span className="mono">{status.user?.login}</span> - mode{' '}
            <span className="mono">{status.mode}</span>
          </div>
        </div>
        <span className="grow" />
        <Badge tone={status.mode === 'read' ? '' : 'warn'}>{status.mode}</Badge>
        <button className="btn" onClick={loadRepos}>
          Load repositories
        </button>
      </div>

      {repos.length === 0 ? (
        <Empty title="No repositories loaded" hint="Press 'Load repositories' to query GitHub." />
      ) : (
        <div className="stack">
          <div className="card">
            <div className="row wrap">
              <select className="select" style={{ maxWidth: 420 }} value={repo} onChange={(e) => selectRepo(e.target.value)}>
                {repos.map((item) => (
                  <option key={item.full_name} value={item.full_name}>
                    {item.full_name} {item.private ? '(private)' : ''}
                  </option>
                ))}
              </select>
              <input className="input" style={{ maxWidth: 200 }} placeholder="branch" value={branch} onChange={(e) => setBranch(e.target.value)} />
              <span className="tiny muted">commits go to this branch (empty = default)</span>
            </div>
          </div>

          <div className="grid cols-2">
            <div className="card">
              <div className="card-title">
                <h3>Files</h3>
                <Badge>{entries.length}</Badge>
              </div>
              <div className="filetree">
                {entries.slice(0, 300).map((entry) => (
                  <button key={entry.path} className={`tree-row ${file?.path === entry.path ? 'active' : ''}`} onClick={() => openFile(entry.path)}>
                    <span className="name mono tiny">{entry.path}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="card col">
              <div className="card-title">
                <h3>History</h3>
                <Badge>{commits.length}</Badge>
              </div>
              <div className="col" style={{ maxHeight: 260, overflow: 'auto' }}>
                {commits.map((commit) => (
                  <div key={commit.sha} className="row" style={{ justifyContent: 'space-between' }}>
                    <div className="grow" style={{ minWidth: 0 }}>
                      <div className="small">{commit.message}</div>
                      <div className="tiny muted">
                        {commit.author} - {commit.date?.slice(0, 10)}
                      </div>
                    </div>
                    <span className="mono tiny">{commit.sha}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {file && (
            <div className="card col">
              <div className="card-title">
                <h3 className="mono">{file.path}</h3>
                <Badge tone="acc">{repo}</Badge>
              </div>
              <textarea
                className="textarea mono"
                style={{ minHeight: 220 }}
                value={file.content}
                onChange={(e) => setFile({ ...file, content: e.target.value })}
              />
              <div className="row wrap">
                <input className="input" style={{ maxWidth: 360 }} value={message} onChange={(e) => setMessage(e.target.value)} placeholder="commit message" />
                <label className="row small">
                  <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
                  I approve writing this file to GitHub
                </label>
                <button className="btn primary" onClick={commit} disabled={busy || !confirm || status.mode === 'read'}>
                  Commit to GitHub
                </button>
                {status.mode === 'read' && <span className="tiny muted">switch mode to write in Settings</span>}
              </div>
            </div>
          )}

          <div className="card col">
            <div className="card-title">
              <h3>Compare branches</h3>
            </div>
            <div className="row wrap">
              <select className="select" style={{ maxWidth: 220 }} value={base} onChange={(e) => setBase(e.target.value)}>
                {branches.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
              <span className="muted small">...</span>
              <select className="select" style={{ maxWidth: 220 }} value={head} onChange={(e) => setHead(e.target.value)}>
                {branches.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
              <button className="btn" onClick={loadDiff}>
                Show diff
              </button>
            </div>
            {diff && (
              <div className="col">
                {diff.files.length === 0 && <div className="muted small">No differences.</div>}
                {diff.files.map((item) => (
                  <div key={item.filename}>
                    <div className="row small">
                      <span className="mono">{item.filename}</span>
                      <Badge>{item.status}</Badge>
                    </div>
                    <pre className="log" style={{ maxHeight: 200 }}>{item.patch || '(no text diff)'}</pre>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
