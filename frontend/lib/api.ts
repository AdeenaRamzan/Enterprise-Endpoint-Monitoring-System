// Phase 1.7 — web console auth helper.
// Stores the bearer token (per-viewer convenience) and attaches it to every
// /api/* call. On a 401 it clears the token and reloads so the login gate
// shows again. All localStorage access is wrapped (private-mode safe).

const TOKEN_KEY = 'cm_token'

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setToken(token: string | null) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    /* ignore (private mode / blocked storage) */
  }
}

export function logout() {
  setToken(null)
  if (typeof window !== 'undefined') window.location.reload()
}

export async function apiFetch(path: string, opts: RequestInit = {}): Promise<Response> {
  const token = getToken()
  const headers: Record<string, string> = { ...(opts.headers as Record<string, string>) }
  if (token) headers['Authorization'] = `Bearer ${token}`
  const res = await fetch(path, { ...opts, headers })
  if (res.status === 401) {
    // Token missing/expired/revoked — drop it and return to the login gate.
    setToken(null)
    if (typeof window !== 'undefined') window.location.reload()
  }
  return res
}

export async function apiJson<T = any>(path: string, opts: RequestInit = {}): Promise<T> {
  const res = await apiFetch(path, opts)
  if (!res.ok) throw new Error(`Request failed: ${res.status}`)
  return res.json()
}

export async function login(username: string, password: string) {
  const res = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!res.ok) {
    const d = await res.json().catch(() => ({}))
    throw new Error(d.detail || `Login failed (${res.status})`)
  }
  const data = await res.json()
  setToken(data.access_token)
  return data
}

export interface SetupStatus {
  needs_setup: boolean
  org_name: string
}

export async function setupStatus(): Promise<SetupStatus> {
  const res = await fetch('/api/setup/status')
  if (!res.ok) throw new Error('Could not reach server')
  return res.json()
}

export async function setupOwner(payload: {
  username: string
  password: string
  display_name?: string
  org_name: string
}) {
  const res = await fetch('/api/setup/owner', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const d = await res.json().catch(() => ({}))
    throw new Error(d.detail || `Setup failed (${res.status})`)
  }
  const data = await res.json()
  setToken(data.access_token)
  return data
}

export async function me() {
  return apiJson('/api/auth/me')
}
