import { useEffect, useState } from 'react'
import { api } from './api'
import { ToastProvider } from './components/ui'
import type { Settings } from './types'
import Login from './pages/Login'
import Dashboard from './pages/Dashboard'
import NewProject from './pages/NewProject'
import Projects from './pages/Projects'
import Workspace from './pages/Workspace'
import Agents from './pages/Agents'
import Models from './pages/Models'
import Github from './pages/Github'
import SettingsPage from './pages/Settings'

export type User = { id: string; username: string }

const NAV = [
  { key: 'dashboard', label: 'Dashboard', icon: '◎' },
  { key: 'new', label: 'New Project', icon: '＋' },
  { key: 'projects', label: 'My Projects', icon: '▤' },
  { key: 'agents', label: 'Agents', icon: '⚙' },
  { key: 'models', label: 'Model Library', icon: '◇' },
  { key: 'github', label: 'GitHub', icon: '⌥' },
  { key: 'settings', label: 'Settings', icon: '≡' },
]

type Route = { name: string; arg?: string }

function parseHash(): Route {
  const raw = window.location.hash.replace(/^#\/?/, '')
  const [name, ...rest] = raw.split('/').filter(Boolean)
  if (!name) return { name: 'dashboard' }
  if (name === 'p' && rest[0]) return { name: 'workspace', arg: rest[0] }
  return { name }
}

export default function App() {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [route, setRoute] = useState<Route>(parseHash())
  const [theme, setTheme] = useState<'dark' | 'light'>('dark')
  const [menuOpen, setMenuOpen] = useState(false)
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    api
      .get<{ user: User }>('/api/auth/me')
      .then((data) => setUser(data.user))
      .catch(() => setUser(null))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    const onHash = () => setRoute(parseHash())
    window.addEventListener('hashchange', onHash)
    if (!window.location.hash) window.location.hash = '#/dashboard'
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  useEffect(() => {
    if (!user) return
    api
      .get<{ settings: Settings }>('/api/settings')
      .then((data) => setTheme(data.settings.theme === 'light' ? 'light' : 'dark'))
      .catch(() => undefined)
  }, [user])

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    const meta = document.querySelector('meta[name="theme-color"]')
    meta?.setAttribute('content', theme === 'dark' ? '#0b1020' : '#f5f7fc')
  }, [theme])

  const toggleTheme = () => {
    const next = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    api.put('/api/settings', { theme: next }).catch(() => undefined)
  }

  const go = (path: string) => {
    window.location.hash = path
    setMenuOpen(false)
  }

  const logout = async () => {
    await api.post('/api/auth/logout').catch(() => undefined)
    setUser(null)
  }

  if (loading) {
    return (
      <div className="auth">
        <div className="col" style={{ alignItems: 'center' }}>
          <div className="brand-mark">A</div>
          <div className="muted small">loading Free-Ares…</div>
        </div>
      </div>
    )
  }

  if (!user) {
    return (
      <ToastProvider>
        <Login onLogin={setUser} theme={theme} onToggleTheme={toggleTheme} />
      </ToastProvider>
    )
  }

  const activeKey = route.name === 'workspace' ? 'projects' : route.name

  return (
    <ToastProvider>
      <div className="app">
        <aside className={`sidebar ${menuOpen ? 'open' : ''}`}>
          <div className="brand">
            <div className="brand-mark">A</div>
            <div>
              <div className="brand-name">Free-Ares</div>
              <div className="brand-sub">autonomous AI dev platform</div>
            </div>
          </div>
          <nav className="nav">
            {NAV.map((item) => (
              <button
                key={item.key}
                className={`nav-item ${activeKey === item.key ? 'active' : ''}`}
                onClick={() => go(item.key === 'new' ? '#/new' : `#/${item.key}`)}
              >
                <span className="ico">{item.icon}</span>
                {item.label}
              </button>
            ))}
          </nav>
          <div className="nav-spacer" />
          <div className="nav-foot">
            <button className="nav-item" onClick={toggleTheme}>
              <span className="ico">{theme === 'dark' ? '☾' : '☀'}</span>
              {theme === 'dark' ? 'Dark theme' : 'Light theme'}
            </button>
            <div className="row" style={{ justifyContent: 'space-between', padding: '4px 8px' }}>
              <span className="small">{user.username}</span>
              <button className="btn ghost sm" onClick={logout}>
                Log out
              </button>
            </div>
          </div>
        </aside>

        <main className="main">
          <header className="topbar">
            <button className="btn ghost sm hide-mobile" onClick={() => setMenuOpen((v) => !v)} aria-label="menu">
              ☰
            </button>
            <button className="btn ghost sm mobile-nav" onClick={() => setMenuOpen((v) => !v)} aria-label="menu">
              ☰
            </button>
            <div className="grow">
              <div className="topbar-title">
                {route.name === 'workspace' ? 'Workspace' : (NAV.find((n) => n.key === activeKey)?.label ?? 'Workspace')}
              </div>
            </div>
            <span className="badge acc tiny">free models only</span>
          </header>

          <div className={`content ${route.name === 'workspace' ? 'wide' : ''}`}>
            {route.name === 'dashboard' && <Dashboard onOpen={go} refreshKey={refresh} />}
            {route.name === 'new' && <NewProject onOpen={go} onCreated={() => setRefresh((n) => n + 1)} />}
            {route.name === 'projects' && <Projects onOpen={go} refreshKey={refresh} />}
            {route.name === 'workspace' && route.arg && <Workspace projectId={route.arg} />}
            {route.name === 'agents' && <Agents />}
            {route.name === 'models' && <Models />}
            {route.name === 'github' && <Github />}
            {route.name === 'settings' && <SettingsPage theme={theme} onToggleTheme={toggleTheme} />}
          </div>
        </main>
      </div>
    </ToastProvider>
  )
}
