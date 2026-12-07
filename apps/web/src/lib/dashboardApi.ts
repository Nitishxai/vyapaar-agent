import type {
  DashboardAuditEvent,
  DashboardBillingRecord,
  DashboardOrder,
  DashboardSummary,
  OwnerDashboardApi,
} from '../types/dashboard'

export class DashboardApiError extends Error {
  readonly code: string

  constructor(code: string, message: string) {
    super(message)
    this.code = code
    this.name = 'DashboardApiError'
  }
}

export class HttpOwnerDashboardApi implements OwnerDashboardApi {
  private readonly fetchImpl: typeof fetch

  constructor(fetchImpl: typeof fetch = (...args) => globalThis.fetch(...args)) {
    this.fetchImpl = fetchImpl === globalThis.fetch
      ? (...args) => globalThis.fetch(...args)
      : fetchImpl
  }

  async getSummary(): Promise<DashboardSummary> {
    return this.getJson<DashboardSummary>('/api/dashboard/summary')
  }

  async listOrders(
    status?: string,
  ): Promise<{ orders: DashboardOrder[]; total: number }> {
    const query = status ? `?status=${encodeURIComponent(status)}` : ''
    return this.getJson(`/api/dashboard/orders${query}`)
  }

  async listBilling(
    status?: string,
  ): Promise<{ payments: DashboardBillingRecord[]; total: number }> {
    const query = status ? `?status=${encodeURIComponent(status)}` : ''
    return this.getJson(`/api/dashboard/billing${query}`)
  }

  async listAuditEvents(
    entityType?: string,
  ): Promise<{ events: DashboardAuditEvent[]; total: number }> {
    const query = entityType ? `?entity_type=${encodeURIComponent(entityType)}` : ''
    return this.getJson(`/api/dashboard/audit${query}`)
  }

  private async getJson<T>(path: string): Promise<T> {
    let response: Response
    try {
      response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })(path, {
        method: 'GET',
        credentials: 'same-origin',
        cache: 'no-store',
      })
    } catch {
      throw new DashboardApiError(
        'DASHBOARD_UNAVAILABLE',
        'Could not reach the local dashboard service. Retry when the server is running.',
      )
    }

    let body: unknown
    try {
      body = await response.json() as unknown
    } catch {
      throw new DashboardApiError(
        'DASHBOARD_INVALID_RESPONSE',
        'The dashboard service returned an unreadable response.',
      )
    }

    if (!response.ok) {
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
          : 'DASHBOARD_ERROR'
        throw new DashboardApiError(code, body.error.message)
      }
      throw new DashboardApiError(
        'DASHBOARD_ERROR',
        'The dashboard request failed.',
      )
    }

    return body as T
  }
}

export const ownerDashboardApi = new HttpOwnerDashboardApi()
