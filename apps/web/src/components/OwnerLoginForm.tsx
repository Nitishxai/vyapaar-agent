import { useState } from 'react'
import type { FormEvent } from 'react'
import { Lock } from 'lucide-react'
import type { OwnerAuthApi, OwnerSession } from '../lib/authApi'

interface OwnerLoginFormProps {
  authApi: OwnerAuthApi
  onAuthenticated: (session: OwnerSession) => void
  onEnterDemo?: () => Promise<void> | void
}

export function OwnerLoginForm({
  authApi,
  onAuthenticated,
  onEnterDemo,
}: OwnerLoginFormProps) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [enteringDemo, setEnteringDemo] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (submitting) return
    setSubmitting(true)
    setError('')
    try {
      const session = await authApi.login(username.trim(), password)
      setPassword('')
      onAuthenticated(session)
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : 'Could not sign in as owner.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  async function handleEnterDemo() {
    if (!onEnterDemo || submitting || enteringDemo) return
    setEnteringDemo(true)
    setError('')
    try {
      await onEnterDemo()
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : 'Could not start interactive demo.',
      )
    } finally {
      setEnteringDemo(false)
    }
  }

  return (
    <section
      aria-labelledby="owner-login-title"
      className="dashboard-panel"
      style={{ maxWidth: 420, margin: '3rem auto' }}
    >
      <div className="panel-header">
        <h2 id="owner-login-title" style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <Lock size={18} aria-hidden="true" />
          Owner Sign In
        </h2>
      </div>
      <p className="muted-text" style={{ marginBottom: '1rem' }}>
        Sign in with your configured owner credentials to access dashboard and inventory controls.
      </p>
      <form onSubmit={(e) => void handleSubmit(e)} style={{ display: 'flex', flexDirection: 'column', gap: '0.85rem' }}>
        <label style={{ display: 'flex', flexDirection: 'column', gap: '0.3rem', fontSize: '0.9rem' }}>
          Username
          <input
            autoComplete="username"
            onChange={(e) => setUsername(e.target.value)}
            required
            style={{ padding: '0.5rem 0.7rem', borderRadius: 8, border: '1px solid #cbd5e1' }}
            type="text"
            value={username}
          />
        </label>
        <label style={{ display: 'flex', flexDirection: 'column', gap: '0.3rem', fontSize: '0.9rem' }}>
          Password
          <input
            autoComplete="current-password"
            onChange={(e) => setPassword(e.target.value)}
            required
            style={{ padding: '0.5rem 0.7rem', borderRadius: 8, border: '1px solid #cbd5e1' }}
            type="password"
            value={password}
          />
        </label>
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
        <button
          className="dashboard-refresh-btn"
          disabled={submitting || enteringDemo}
          type="submit"
        >
          {submitting ? 'Signing in...' : 'Sign in'}
        </button>
      </form>
      {onEnterDemo && (
        <div style={{ marginTop: '1.25rem', paddingTop: '1rem', borderTop: '1px solid #e2e8f0' }}>
          <p className="muted-text" style={{ marginBottom: '0.6rem', fontSize: '0.85rem' }}>
            Evaluating Vyapaar Agent? Explore an isolated sample workspace without owner credentials.
          </p>
          <button
            className="panel-link-btn"
            disabled={submitting || enteringDemo}
            onClick={() => void handleEnterDemo()}
            style={{ width: '100%', textAlign: 'center', padding: '0.55rem 0.9rem' }}
            type="button"
          >
            {enteringDemo ? 'Entering Demo...' : 'Explore Interactive Demo'}
          </button>
        </div>
      )}
    </section>
  )
}
