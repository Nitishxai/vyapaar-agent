import type {
  AgentRunDetail,
  AgentRunSummary,
  BusinessSummaryResponse,
  DashboardAuditEvent,
  DashboardBillingRecord,
  SupplierReorder,
  SupplierReorderRecommendation,
  UdhaarCustomer,
  UdhaarLedgerEntry,
} from '../types/dashboard'
import type { Product } from '../types/inventory'

export interface DemoSession {
  authenticated: boolean
  mode: 'demo'
  banner: string
  expires_at: string
  csrf_token?: string
}

export interface DemoOrder {
  order_id: number
  status: string
  total_paise: number
  created_at: string
  updated_at: string
  items: Array<{
    product_id: number
    product_name: string
    unit: string | null
    quantity: number
    unit_price_paise: number
    line_total_paise: number
  }>
  payment: {
    payment_id: number
    status: string
    amount_paise: number
    simulated_reference: string
  } | null
}

export interface DemoPaymentSession {
  id: number
  order_id: number
  amount_paise: number
  status: 'PENDING' | 'PAID_SIMULATED' | 'PAYMENT_FAILED' | 'EXPIRED'
  simulated_reference: string
  simulation_action_token: string | null
  simulation_label?: string
}

export interface DemoApi {
  getSession(): Promise<DemoSession | null>
  enterDemo(): Promise<DemoSession>
  exitDemo(): Promise<void>
  resetDemo(): Promise<{ reset: boolean; banner: string }>
  getSummary(): Promise<BusinessSummaryResponse & { mode: string; banner: string }>
  listProducts(): Promise<{ products: Product[]; count: number }>
  createProduct(input: {
    name: string
    sku: string
    unit_price: number
    stock_quantity: number
    low_stock_threshold: number
    unit: string
    category: string
  }): Promise<Product>
  updateProduct(
    productId: number,
    patch: {
      name?: string
      unit_price?: number
      stock_quantity?: number
      low_stock_threshold?: number
    },
  ): Promise<Product>
  deleteProduct(productId: number): Promise<{ deleted: boolean; product_id: number }>
  listCustomers(): Promise<{ customers: UdhaarCustomer[]; total: number }>
  createCustomer(input: {
    name: string
    phone?: string
    credit_limit_paise: number
    notes?: string
  }): Promise<UdhaarCustomer>
  listOrders(): Promise<{ orders: DemoOrder[]; total: number }>
  createOrder(items: Array<{ product_id: number; quantity: number }>): Promise<{ order_id: number }>
  createSimulatedPayment(orderId: number): Promise<DemoPaymentSession>
  completeSimulatedPayment(
    paymentId: number,
    orderId: number,
    action: 'success' | 'failure',
    token: string,
  ): Promise<DemoPaymentSession>
  updateCustomer?(customerId: number, patch: { name?: string; phone?: string; credit_limit_paise?: number; notes?: string }): Promise<UdhaarCustomer>
  cancelOrder?(orderId: number): Promise<{ order_id: number; status: string }>
  listBilling?(): Promise<{ payments: DashboardBillingRecord[]; total: number }>
  downloadInvoicePdf?(orderId: number): Promise<{ blob: Blob; filename: string }>
  listLedger?(customerId?: number): Promise<{ entries: UdhaarLedgerEntry[]; total: number }>
  recordCredit?(input: { customer_id: number; amount_paise: number; due_date?: string; order_id?: number; idempotency_key: string; notes?: string }): Promise<UdhaarLedgerEntry>
  recordRepayment?(input: { customer_id: number; amount_paise: number; repayment_method?: string; order_id?: number; idempotency_key: string; notes?: string }): Promise<UdhaarLedgerEntry>
  listApprovals?(): Promise<{ recommendations: SupplierReorderRecommendation[]; reorders: SupplierReorder[] }>
  createApprovalDraft?(input: { product_id: number; supplier_name: string; recommended_qty: number; estimated_unit_cost_paise: number; idempotency_key: string; notes?: string }): Promise<SupplierReorder>
  decideApproval?(reorderId: number, decision: 'approved' | 'rejected', decisionNote?: string): Promise<SupplierReorder>
  listAgentRuns?(): Promise<{ runs: AgentRunSummary[]; count: number }>
  getAgentRun?(runId: string): Promise<AgentRunDetail>
  listAuditEvents?(): Promise<{ events: DashboardAuditEvent[]; total: number }>
  createChatDraft?(orderText: string, idempotencyKey?: string): Promise<{ status: string; order: DemoOrder | null; message: string }>
  confirmChatOrder?(orderId: number): Promise<DemoOrder>
}

function readDemoCsrfCookie(): string {
  if (typeof document === 'undefined' || !document.cookie) return ''
  for (const part of document.cookie.split(';')) {
    const [k, ...rest] = part.trim().split('=')
    if (k === 'vyapaar_demo_csrf') {
      return decodeURIComponent(rest.join('='))
    }
  }
  return ''
}

export class HttpDemoApi implements DemoApi {
  private readonly fetchImpl: typeof fetch
  private csrfToken = ''

  constructor(fetchImpl: typeof fetch = (...args) => globalThis.fetch(...args)) {
    this.fetchImpl = fetchImpl === globalThis.fetch
      ? (...args) => globalThis.fetch(...args)
      : fetchImpl
  }

  private getCsrf(): string {
    return readDemoCsrfCookie() || this.csrfToken
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await ((...args: Parameters<typeof fetch>) => {
      const fn = this.fetchImpl
      return fn(...args)
    })(path, {
      credentials: 'same-origin',
      cache: 'no-store',
      ...init,
    })
    const body = await response.json().catch(() => null) as Record<string, unknown> | null
    if (!response.ok) {
      const msg = (body && typeof body.error === 'object' && body.error !== null && 'message' in body.error)
        ? String((body.error as { message: unknown }).message)
        : 'Demo request failed.'
      throw new Error(msg)
    }
    return body as T
  }

  async getSession(): Promise<DemoSession | null> {
    const response = await ((...args: Parameters<typeof fetch>) => {
      const fn = this.fetchImpl
      return fn(...args)
    })('/api/demo/session', {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
    })
    if (response.status === 401) return null
    if (!response.ok) throw new Error('Could not check demo session.')
    const data = await response.json() as DemoSession
    if (data.csrf_token) this.csrfToken = data.csrf_token
    return data
  }

  async enterDemo(): Promise<DemoSession> {
    const data = await this.request<DemoSession>('/api/demo/enter', { method: 'POST' })
    if (data.csrf_token) this.csrfToken = data.csrf_token
    return data
  }

  async exitDemo(): Promise<void> {
    await this.request('/api/demo/exit', {
      method: 'POST',
      headers: { 'X-CSRF-Token': this.getCsrf() },
    })
    this.csrfToken = ''
  }

  async resetDemo(): Promise<{ reset: boolean; banner: string }> {
    return this.request('/api/demo/reset', {
      method: 'POST',
      headers: { 'X-CSRF-Token': this.getCsrf() },
    })
  }

  async getSummary(): Promise<BusinessSummaryResponse & { mode: string; banner: string }> {
    return this.request('/api/demo/summary')
  }

  async listProducts(): Promise<{ products: Product[]; count: number }> {
    return this.request('/api/demo/products')
  }

  async createProduct(input: {
    name: string
    sku: string
    unit_price: number
    stock_quantity: number
    low_stock_threshold: number
    unit: string
    category: string
  }): Promise<Product> {
    return this.request('/api/demo/products', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify(input),
    })
  }

  async updateProduct(
    productId: number,
    patch: {
      name?: string
      unit_price?: number
      stock_quantity?: number
      low_stock_threshold?: number
    },
  ): Promise<Product> {
    return this.request(`/api/demo/products/${productId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify(patch),
    })
  }

  async deleteProduct(productId: number): Promise<{ deleted: boolean; product_id: number }> {
    return this.request(`/api/demo/products/${productId}`, {
      method: 'DELETE',
      headers: { 'X-CSRF-Token': this.getCsrf() },
    })
  }

  async listCustomers(): Promise<{ customers: UdhaarCustomer[]; total: number }> {
    return this.request('/api/demo/customers')
  }

  async createCustomer(input: {
    name: string
    phone?: string
    credit_limit_paise: number
    notes?: string
  }): Promise<UdhaarCustomer> {
    return this.request('/api/demo/customers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify(input),
    })
  }

  async listOrders(): Promise<{ orders: DemoOrder[]; total: number }> {
    return this.request('/api/demo/orders')
  }

  async createOrder(items: Array<{ product_id: number; quantity: number }>): Promise<{ order_id: number }> {
    return this.request('/api/demo/orders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify({ items }),
    })
  }

  async createSimulatedPayment(orderId: number): Promise<DemoPaymentSession> {
    return this.request('/api/demo/payments/simulated', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify({ order_id: orderId }),
    })
  }

  async completeSimulatedPayment(
    paymentId: number,
    orderId: number,
    action: 'success' | 'failure',
    token: string,
  ): Promise<DemoPaymentSession> {
    return this.request(`/api/demo/payments/simulated/${paymentId}/complete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify({
        order_id: orderId,
        action,
        simulation_action_token: token,
      }),
    })
  }

  async updateCustomer(
    customerId: number,
    patch: { name?: string; phone?: string; credit_limit_paise?: number; notes?: string },
  ): Promise<UdhaarCustomer> {
    return this.request(`/api/demo/customers/${customerId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify(patch),
    })
  }

  async cancelOrder(orderId: number): Promise<{ order_id: number; status: string }> {
    return this.request(`/api/demo/orders/${orderId}/cancel`, {
      method: 'POST',
      headers: { 'X-CSRF-Token': this.getCsrf() },
    })
  }

  async listBilling(): Promise<{ payments: DashboardBillingRecord[]; total: number }> {
    return this.request('/api/demo/billing')
  }

  async downloadInvoicePdf(orderId: number): Promise<{ blob: Blob; filename: string }> {
    const response = await ((...args: Parameters<typeof fetch>) => {
      const fn = this.fetchImpl
      return fn(...args)
    })(`/api/demo/orders/${orderId}/invoice/pdf`, {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
    })
    if (!response.ok) throw new Error('Could not download demo invoice PDF.')
    const blob = await response.blob()
    return { blob, filename: `demo-invoice-${orderId}.pdf` }
  }

  async listLedger(customerId?: number): Promise<{ entries: UdhaarLedgerEntry[]; total: number }> {
    const q = customerId ? `?customer_id=${encodeURIComponent(String(customerId))}` : ''
    return this.request(`/api/demo/ledger${q}`)
  }

  async recordCredit(input: {
    customer_id: number
    amount_paise: number
    due_date?: string
    order_id?: number
    idempotency_key: string
    notes?: string
  }): Promise<UdhaarLedgerEntry> {
    return this.request('/api/demo/ledger/credit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify(input),
    })
  }

  async recordRepayment(input: {
    customer_id: number
    amount_paise: number
    repayment_method?: string
    order_id?: number
    idempotency_key: string
    notes?: string
  }): Promise<UdhaarLedgerEntry> {
    return this.request('/api/demo/ledger/repayment', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify(input),
    })
  }

  async listApprovals(): Promise<{ recommendations: SupplierReorderRecommendation[]; reorders: SupplierReorder[] }> {
    return this.request('/api/demo/approvals')
  }

  async createApprovalDraft(input: {
    product_id: number
    supplier_name: string
    recommended_qty: number
    estimated_unit_cost_paise: number
    idempotency_key: string
    notes?: string
  }): Promise<SupplierReorder> {
    return this.request('/api/demo/approvals', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify(input),
    })
  }

  async decideApproval(
    reorderId: number,
    decision: 'approved' | 'rejected',
    decisionNote = '',
  ): Promise<SupplierReorder> {
    return this.request(`/api/demo/approvals/${reorderId}/decide`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify({ decision, decision_note: decisionNote }),
    })
  }

  async listAgentRuns(): Promise<{ runs: AgentRunSummary[]; count: number }> {
    return this.request('/api/demo/agent/runs')
  }

  async getAgentRun(runId: string): Promise<AgentRunDetail> {
    return this.request(`/api/demo/agent/runs/${encodeURIComponent(runId)}`)
  }

  async listAuditEvents(): Promise<{ events: DashboardAuditEvent[]; total: number }> {
    return this.request('/api/demo/audit')
  }

  async createChatDraft(
    orderText: string,
    idempotencyKey?: string,
  ): Promise<{ status: string; order: DemoOrder | null; message: string }> {
    return this.request('/api/demo/chat/draft', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': this.getCsrf() },
      body: JSON.stringify({ order_text: orderText, idempotency_key: idempotencyKey }),
    })
  }

  async confirmChatOrder(orderId: number): Promise<DemoOrder> {
    return this.request(`/api/demo/chat/orders/${orderId}/confirm`, {
      method: 'POST',
      headers: { 'X-CSRF-Token': this.getCsrf() },
    })
  }
}

export const demoWorkspaceApi = new HttpDemoApi()
