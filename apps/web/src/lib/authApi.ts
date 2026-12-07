export interface OwnerSession {
  authenticated: boolean
  username: string
  role: 'owner'
  expires_at: string
  csrf_token?: string
}

export interface OwnerAuthApi {
  getSession(): Promise<OwnerSession | null>
  login(username: string, password: string): Promise<OwnerSession>
  logout(): Promise<void>
  revokeAllSessions(): Promise<void>
}

export class AuthApiError extends Error {
  readonly code: string

  constructor(code: string, message: string) {
    super(message)
    this.code = code
    this.name = 'AuthApiError'
  }
}

export function readCsrfCookie(): string | null {
  if (typeof document === 'undefined' || !document.cookie) return null
  for (const part of document.cookie.split(';')) {
    const [rawKey, ...rest] = part.trim().split('=')
    if (rawKey === 'vyapaar_csrf_token') {
      const value = rest.join('=')
      return value ? decodeURIComponent(value) : null
    }
  }
  return null
}

function errorFromBody(body: unknown, fallback: string): AuthApiError {
  if (
    typeof body === 'object'
    && body !== null
    && 'error' in body
    && typeof body.error === 'object'
    && body.error !== null
    && 'message' in body.error
    && typeof body.error.message === 'string'
  ) {
    const code = 'code' in body.error && typeof body.error.code === 'string'
      ? body.error.code
      : 'AUTH_ERROR'
    return new AuthApiError(code, body.error.message)
  }
  return new AuthApiError('AUTH_ERROR', fallback)
}

export class HttpOwnerAuthApi implements OwnerAuthApi {
  private readonly fetchImpl: typeof fetch
  private csrfToken: string | null = null

  constructor(fetchImpl: typeof fetch = (...args) => globalThis.fetch(...args)) {
    this.fetchImpl = fetchImpl === globalThis.fetch
      ? (...args) => globalThis.fetch(...args)
      : fetchImpl
  }

  private currentCsrf(): string | null {
    return this.csrfToken ?? readCsrfCookie()
  }

  async getSession(): Promise<OwnerSession | null> {
    const response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })('/api/auth/session', {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
    })
    if (response.status === 401) return null
    const body = await response.json() as unknown
    if (!response.ok) throw errorFromBody(body, 'Could not verify owner session.')
    return body as OwnerSession
  }

  async login(username: string, password: string): Promise<OwnerSession> {
    const response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ username, password }),
    })
    const body = await response.json() as unknown
    if (!response.ok) throw errorFromBody(body, 'Invalid username or password.')
    const session = body as OwnerSession
    this.csrfToken = session.csrf_token ?? readCsrfCookie()
    return session
  }

  async logout(): Promise<void> {
    const csrf = this.currentCsrf()
    const response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })('/api/auth/logout', {
      method: 'POST',
      headers: csrf ? { 'X-CSRF-Token': csrf } : {},
      credentials: 'same-origin',
    })
    this.csrfToken = null
    if (!response.ok && response.status !== 401) {
      const body = await response.json() as unknown
      throw errorFromBody(body, 'Could not log out cleanly.')
    }
  }

  async revokeAllSessions(): Promise<void> {
    const csrf = this.currentCsrf()
    const response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })('/api/auth/revoke-all', {
      method: 'POST',
      headers: csrf ? { 'X-CSRF-Token': csrf } : {},
      credentials: 'same-origin',
    })
    this.csrfToken = null
    if (!response.ok) {
      const body = await response.json() as unknown
      throw errorFromBody(body, 'Could not revoke sessions.')
    }
  }
}

export const ownerAuthApi = new HttpOwnerAuthApi()
