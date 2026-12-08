import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError } from '../api'
import type { TreeNode } from '../types'
import { Empty, useToast } from './ui'

function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

const TOKEN = new RegExp(
  [
    '("([^"\\\\]|\\\\.)*"|\'([^\'\\\\]|\\\\.)*\')', // strings
    '(#.*|//[^\n]*)', // comments
    '(\\b\\d+(?:\\.\\d+)?\\b)', // numbers
    '(\\b(?:def|class|import|from|return|if|else|elif|for|while|try|except|with|as|async|await|const|let|var|function|export|default|type|interface|new|throw|catch|finally|true|false|None|True|False|null|undefined)\\b)',
  ].join('|'),
  'g',
)

/** One pass over the source: text is escaped per token, never re-scanned. */
function highlight(code: string): string {
  let out = ''
  let last = 0
  for (const match of code.matchAll(TOKEN)) {
    const index = match.index ?? 0
    out += escapeHtml(code.slice(last, index))
    const token = match[0]
    const cls = match[1]
      ? 'tok-str'
      : match[2]
        ? 'tok-com'
        : match[3]
          ? 'tok-num'
          : 'tok-key'
    out += `<span class="${cls}">${escapeHtml(token)}</span>`
    last = index + token.length
  }
  return out + escapeHtml(code.slice(last))
}

export default function FileBrowser({ projectId, refreshKey = 0 }: { projectId: string; refreshKey?: number }) {
  const [tree, setTree] = useState<TreeNode[]>([])
  const [path, setPath] = useState('')
  const [content, setContent] = useState('')
  const [original, setOriginal] = useState('')
  const [binary, setBinary] = useState(false)
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const toast = useToast()

  const loadTree = useCallback(async () => {
    try {
      const data = await api.get<{ tree: TreeNode[] }>(`/api/projects/${projectId}/tree?depth=4`)
      setTree(data.tree)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot load files')
    }
  }, [projectId, toast])

  useEffect(() => {
    loadTree()
  }, [loadTree, refreshKey])

  const openFile = async (target: string) => {
    try {
      const data = await api.get<{ content: string; binary: boolean }>(
        `/api/projects/${projectId}/file?path=${encodeURIComponent(target)}`,
      )
      setPath(target)
      setContent(data.content)
      setOriginal(data.content)
      setBinary(data.binary)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'cannot open file')
    }
  }

  const save = async () => {
    setBusy(true)
    try {
      await api.put(`/api/projects/${projectId}/file`, { path, content })
      setOriginal(content)
      toast.push('ok', `saved ${path}`)
      loadTree()
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'save failed')
    } finally {
      setBusy(false)
    }
  }

  const createItem = async (isDir: boolean) => {
    const name = window.prompt(isDir ? 'New folder path (e.g. src/utils)' : 'New file path (e.g. src/app.py)')
    if (!name) return
    try {
      if (isDir) {
        await api.post(`/api/projects/${projectId}/mkdir`, { path: name })
      } else {
        await api.put(`/api/projects/${projectId}/file`, { path: name, content: '' })
      }
      loadTree()
      if (!isDir) openFile(name)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'create failed')
    }
  }

  const renameItem = async () => {
    if (!path) return
    const target = window.prompt('Rename to', path)
    if (!target || target === path) return
    try {
      await api.post(`/api/projects/${projectId}/rename`, { path, to: target })
      setPath(target)
      loadTree()
      toast.push('ok', 'renamed')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'rename failed')
    }
  }

  const deleteItem = async () => {
    if (!path) return
    if (!window.confirm(`Delete ${path}? This cannot be undone.`)) return
    try {
      await api.post(`/api/projects/${projectId}/delete`, { path, confirm: true })
      setPath('')
      setContent('')
      setOriginal('')
      loadTree()
      toast.push('ok', 'deleted')
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'delete failed')
    }
  }

  const upload = async (file: File) => {
    const targetDir = path.includes('/') ? path.slice(0, path.lastIndexOf('/') + 1) : ''
    try {
      await api.upload(
        `/api/projects/${projectId}/upload?path=${encodeURIComponent(targetDir + file.name)}`,
        file,
      )
      loadTree()
      toast.push('ok', `uploaded ${file.name}`)
    } catch (err) {
      toast.push('err', err instanceof ApiError ? err.message : 'upload failed')
    }
  }

  const download = () => {
    if (!path) return
    window.open(`/api/projects/${projectId}/download?path=${encodeURIComponent(path)}`, '_blank')
  }

  const rows = useMemo(() => {
    const items: { node: TreeNode; depth: number }[] = []
    const walk = (nodes: TreeNode[], depth: number) => {
      for (const node of nodes) {
        items.push({ node, depth })
        if (node.type === 'dir' && open[node.path] && node.children) walk(node.children, depth + 1)
      }
    }
    walk(tree, 0)
    return items
  }, [tree, open])

  const dirty = content !== original

  return (
    <div className="files-layout">
      <div className="card tight">
        <div className="card-title" style={{ marginBottom: 8 }}>
          <span className="small muted">Files</span>
          <div className="row" style={{ gap: 4 }}>
            <button className="btn ghost sm" title="new file" onClick={() => createItem(false)}>
              +
            </button>
            <button className="btn ghost sm" title="new folder" onClick={() => createItem(true)}>
              /
            </button>
            <button className="btn ghost sm" title="upload" onClick={() => fileRef.current?.click()}>
              up
            </button>
            <button className="btn ghost sm" title="refresh" onClick={loadTree}>
              o
            </button>
          </div>
        </div>
        <input
          ref={fileRef}
          type="file"
          style={{ display: 'none' }}
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) upload(file)
            e.target.value = ''
          }}
        />
        <div className="filetree">
          {rows.length === 0 && <div className="muted small">No files yet.</div>}
          {rows.map(({ node, depth }) => (
            <button
              key={node.path}
              className={`tree-row ${path === node.path ? 'active' : ''}`}
              style={{ paddingLeft: 6 + depth * 14 }}
              onClick={() => {
                if (node.type === 'dir') {
                  setOpen((prev) => ({ ...prev, [node.path]: !prev[node.path] }))
                } else {
                  openFile(node.path)
                }
              }}
            >
              <span>{node.type === 'dir' ? (open[node.path] ? '-' : '+') : node.type === 'symlink' ? '@' : '.'}</span>
              <span className="name">{node.name}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="editor-shell">
        <div className="editor-head">
          <span className="mono small">{path || 'no file selected'}</span>
          {dirty && <span className="badge warn tiny">unsaved</span>}
          <span className="grow" />
          <button className="btn ghost sm" disabled={!path} onClick={renameItem}>
            Rename
          </button>
          <button className="btn ghost sm" disabled={!path} onClick={download}>
            Download
          </button>
          <button className="btn ghost sm" disabled={!path} onClick={deleteItem}>
            Delete
          </button>
          <button className="btn primary sm" disabled={!path || busy || binary || !dirty} onClick={save}>
            Save
          </button>
        </div>
        {path ? (
          binary ? (
            <Empty title="Binary file" hint="This file cannot be edited in the browser." />
          ) : (
            <div className="editor-area">
              <pre dangerouslySetInnerHTML={{ __html: highlight(content + '\n') }} />
              <textarea
                spellCheck={false}
                value={content}
                onChange={(e) => setContent(e.target.value)}
                aria-label="code editor"
              />
            </div>
          )
        ) : (
          <Empty title="Select a file" hint="Pick a file in the tree, or create a new one." />
        )}
      </div>
    </div>
  )
}
