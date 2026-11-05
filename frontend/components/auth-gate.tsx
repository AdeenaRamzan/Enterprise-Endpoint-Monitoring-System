'use client'

import { useEffect, useState } from 'react'
import { ShieldCheck, LockKeyhole, Loader2 } from 'lucide-react'
import { getToken, login, me, setupOwner, setupStatus } from '@/lib/api'

type Phase = 'loading' | 'setup' | 'login' | 'authed'

export default function AuthGate({ children }: { children: React.ReactNode }) {
  const [phase, setPhase] = useState<Phase>('loading')
  const [org, setOrg] = useState('Cyber Monitor')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  // login fields
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  // setup extra fields
  const [confirm, setConfirm] = useState('')
  const [orgName, setOrgName] = useState('')

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const status = await setupStatus()
        if (cancelled) return
        setOrg(status.org_name || 'Cyber Monitor')
        setOrgName(status.org_name || '')
        if (status.needs_setup) {
          setPhase('setup')
          return
        }
        // Owner exists — do we already hold a valid token?
        if (getToken()) {
          try {
            await me()
            if (!cancelled) setPhase('authed')
            return
          } catch {
            /* token invalid -> fall through to login */
          }
        }
        if (!cancelled) setPhase('login')
      } catch {
        // Server unreachable: show login so the user can retry.
        if (!cancelled) setPhase('login')
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  const doLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      await login(username, password)
      setPhase('authed')
    } catch (err: any) {
      setError(err.message || 'Login failed')
    } finally {
      setBusy(false)
    }
  }

  const doSetup = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    if (password !== confirm) {
      setError('Passwords do not match')
      return
    }
    setBusy(true)
    try {
      await setupOwner({ username, password, org_name: orgName || 'Cyber Monitor' })
      setPhase('authed')
    } catch (err: any) {
      setError(err.message || 'Setup failed')
    } finally {
      setBusy(false)
    }
  }

  if (phase === 'authed') return <>{children}</>

  if (phase === 'loading') {
    return (
      <div className="auth-screen">
        <div className="auth-loading">
          <Loader2 className="spin" />
          <span>Connecting to {org}…</span>
        </div>
      </div>
    )
  }

  return (
    <div className="auth-screen">
      <div className="auth-card">
        <div className="auth-brand">
          <div className="auth-mark">
            <ShieldCheck />
          </div>
          <div>
            <b>
              CYBER<span>MONITOR</span>
            </b>
            <small>{phase === 'setup' ? 'FIRST-RUN SETUP' : 'SECURITY CONSOLE'}</small>
          </div>
        </div>

        {phase === 'setup' ? (
          <>
            <h1>Create the owner account</h1>
            <p className="auth-sub">
              No account exists yet. Create the Owner — the only account with full
              control. There are no default credentials.
            </p>
            <form onSubmit={doSetup}>
              <label>
                Organization name
                <input
                  value={orgName}
                  onChange={(e) => setOrgName(e.target.value)}
                  placeholder="Acme Corporation"
                  autoComplete="organization"
                />
              </label>
              <label>
                Owner username
                <input
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="owner"
                  autoComplete="username"
                  required
                />
              </label>
              <label>
                Password
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="new-password"
                  required
                />
              </label>
              <label>
                Confirm password
                <input
                  type="password"
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  autoComplete="new-password"
                  required
                />
              </label>
              <p className="auth-hint">
                Minimum 12 characters, with upper- and lower-case letters and a digit.
              </p>
              {error && <div className="auth-error">{error}</div>}
              <button className="auth-submit" type="submit" disabled={busy}>
                {busy ? <Loader2 className="spin" /> : <LockKeyhole />} Create owner & sign in
              </button>
            </form>
          </>
        ) : (
          <>
            <h1>Sign in</h1>
            <p className="auth-sub">Enter your console credentials to continue.</p>
            <form onSubmit={doLogin}>
              <label>
                Username
                <input
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  autoComplete="username"
                  required
                  autoFocus
                />
              </label>
              <label>
                Password
                <input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  required
                />
              </label>
              {error && <div className="auth-error">{error}</div>}
              <button className="auth-submit" type="submit" disabled={busy}>
                {busy ? <Loader2 className="spin" /> : <LockKeyhole />} Sign in
              </button>
            </form>
          </>
        )}
      </div>
    </div>
  )
}
