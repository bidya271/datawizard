import { useState } from 'react'
import './Login.css'

const FIXED_USERNAME = 'asgebi'
const FIXED_PASSWORD = 'password123'

export default function Login({ onLoginSuccess, authKey = 'data_plumber_auth' }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')

  function handleSubmit(e) {
    e.preventDefault()
    if (username.trim() !== FIXED_USERNAME || password !== FIXED_PASSWORD) {
      setError('Invalid username or password.')
      return
    }
    try {
      localStorage.setItem(authKey, '1')
    } catch {}
    setError('')
    onLoginSuccess?.()
  }

  return (
    <div className="login-page">
      <div className="login-card">
        <h1>DataPlumber Login</h1>

        <form onSubmit={handleSubmit} className="login-form">
          <label>
            <span>Username</span>
            <input
              type="text"
              value={username}
              onChange={e => setUsername(e.target.value)}
              autoComplete="username"
            />
          </label>

          <label>
            <span>Password</span>
            <input
              type="password"
              value={password}
              onChange={e => setPassword(e.target.value)}
              autoComplete="current-password"
            />
          </label>

          {error ? <div className="login-error">{error}</div> : null}
          <button type="submit" className="login-btn">Login</button>
        </form>
      </div>
    </div>
  )
}
