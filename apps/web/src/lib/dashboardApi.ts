import type {
  AgentRunDetail,
  AgentRunSummary,
  BusinessSummaryExplainResponse,
  BusinessSummaryResponse,
  SupplierReorder,
  SupplierReorderRecommendation,
  UdhaarCustomer,
  UdhaarLedgerEntry,
  DashboardAuditEvent,
  DashboardBillingRecord,
  DashboardOrder,
  DashboardSummary,
  OwnerDashboardApi,
} from '../types/dashboard'

function readCsrfTokenFromCookie(): string {
  if (typeof document === 'undefined' || !document.cookie) return ''
  for (const part of document.cookie.split(';')) {
    const [k, ...rest] = part.trim().split('=')
    if (k === 'vyapaar_csrf_token') {
      return decodeURIComponent(rest.join('='))
    }
  }
  return ''
}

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

  async listAgentRuns(
    limit = 50,
  ): Promise<{ runs: AgentRunSummary[]; count: number }> {
    return this.getJson(`/api/agent/runs?limit=${encodeURIComponent(String(limit))}`)
  }

  async getAgentRun(runId: string): Promise<AgentRunDetail> {
    return this.getJson(`/api/agent/runs/${encodeURIComponent(runId)}`)
  }

  async listApprovals(): Promise<{ recommendations: SupplierReorderRecommendation[]; reorders: SupplierReorder[]; total: number }> {
    return this.getJson('/api/dashboard/approvals')
  }

  async createApprovalDraft(input: {
    product_id: number
    supplier_name: string
    recommended_qty: number
    estimated_unit_cost_paise: number
    idempotency_key: string
    notes?: string
  }): Promise<SupplierReorder> {
    return this.postJson('/api/dashboard/approvals', input)
  }

  async decideApproval(reorderId: number, decision: 'approved' | 'rejected', decisionNote = ''): Promise<SupplierReorder> {
    return this.postJson(`/api/dashboard/approvals/${reorderId}/decide`, {
      decision,
      decision_note: decisionNote,
    })
  }

  async listCustomers(overdueOnly = false): Promise<{ customers: UdhaarCustomer[]; total: number }> {
    return this.getJson(`/api/dashboard/customers${overdueOnly ? '?overdue_only=true' : ''}`)
  }

  async createCustomer(input: { name: string; phone?: string; credit_limit_paise: number; notes?: string }): Promise<UdhaarCustomer> {
    return this.postJson('/api/dashboard/customers', input)
  }

  async listLedger(customerId?: number): Promise<{ entries: UdhaarLedgerEntry[]; total: number }> {
    const query = customerId ? `?customer_id=${encodeURIComponent(String(customerId))}` : ''
    return this.getJson(`/api/dashboard/ledger${query}`)
  }

  async recordCredit(input: {
    customer_id: number
    amount_paise: number
    due_date?: string
    order_id?: number
    idempotency_key: string
    notes?: string
  }): Promise<UdhaarLedgerEntry> {
    return this.postJson('/api/dashboard/ledger/credit', input)
  }

  async recordRepayment(input: {
    customer_id: number
    amount_paise: number
    repayment_method?: string
    order_id?: number
    idempotency_key: string
    notes?: string
  }): Promise<UdhaarLedgerEntry> {
    return this.postJson('/api/dashboard/ledger/repayment', input)
  }

  async getBusinessSummary(): Promise<BusinessSummaryResponse> {
    return this.getJson('/api/dashboard/business-summary')
  }

  async explainBusinessSummary(): Promise<BusinessSummaryExplainResponse> {
    return this.postJson('/api/dashboard/business-summary/explain', {})
  }

  private async postJson<T>(path: string, body: unknown): Promise<T> {
    let response: Response
    try {
      response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })(path, {
        method: 'POST',
        credentials: 'same-origin',
        cache: 'no-store',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': readCsrfTokenFromCookie(),
        },
        body: JSON.stringify(body),
      })
    } catch {
      throw new DashboardApiError(
        'DASHBOARD_UNAVAILABLE',
        'Could not reach the local dashboard service. Retry when the server is running.',
      )
    }

    let parsed: unknown
    try {
      parsed = await response.json() as unknown
    } catch {
      throw new DashboardApiError(
        'DASHBOARD_INVALID_RESPONSE',
        'The dashboard service returned an unreadable response.',
      )
    }

    if (!response.ok) {
      if (
        typeof parsed === 'object'
        && parsed !== null
        && 'error' in parsed
        && typeof parsed.error === 'object'
        && parsed.error !== null
        && 'message' in parsed.error
        && typeof parsed.error.message === 'string'
      ) {
        const code = 'code' in parsed.error && typeof parsed.error.code === 'string'
          ? parsed.error.code
          : 'DASHBOARD_ERROR'
        throw new DashboardApiError(code, parsed.error.message)
      }
      throw new DashboardApiError('DASHBOARD_ERROR', 'The dashboard request failed.')
    }
    return parsed as T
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
