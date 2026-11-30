import { useState } from 'react'
import { api, ApiError } from '../api'
import type { User } from '../App'

export default function Login({
  onLogin,
  theme,
  onToggleTheme,
}: {
  onLogin: (user: User) => void
  theme: string
  onToggleTheme: () => void
}) {
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const data = await api.post<{ user: User }>('/api/auth/login', { username, password })
      onLogin(data.user)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'login failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth">
      <form className="card auth-card" onSubmit={submit}>
        <div className="brand">
          <div className="brand-mark">A</div>
          <div>
            <div className="brand-name">Free-Ares</div>
            <div className="brand-sub">autonomous AI development · free models only</div>
          </div>
        </div>
        <div className="field">
          <label className="label" htmlFor="user">
            Username
          </label>
          <input
            id="user"
            className="input"
            value={username}
            autoComplete="username"
            onChange={(e) => setUsername(e.target.value)}
          />
        </div>
        <div className="field">
          <label className="label" htmlFor="pass">
            Password
          </label>
          <input
            id="pass"
            type="password"
            className="input"
            value={password}
            autoComplete="current-password"
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
        {error && <div className="badge err">{error}</div>}
        <button className="btn primary block" disabled={busy} type="submit">
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <span className="tiny muted">First run? See data/admin-password.txt on the server.</span>
          <button type="button" className="btn ghost sm" onClick={onToggleTheme}>
            {theme === 'dark' ? '☀' : '☾'}
          </button>
        </div>
      </form>
    </div>
  )
}
