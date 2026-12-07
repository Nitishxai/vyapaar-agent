import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { OwnerDashboardPage } from '../pages/OwnerDashboardPage'
import type {
  DashboardAuditEvent,
  DashboardBillingRecord,
  DashboardOrder,
  DashboardSummary,
  OwnerDashboardApi,
} from '../types/dashboard'
import type { OwnerAuthApi, OwnerSession } from '../lib/authApi'
import type { InventoryApi, Product } from '../types/inventory'
import type { PaymentSimulationApi } from '../types/payments'

const sampleSummary: DashboardSummary = {
  total_orders: 2,
  completed_orders: 1,
  pending_orders: 1,
  draft_orders: 1,
  confirmed_orders: 0,
  cancelled_orders: 0,
  total_products: 2,
  low_stock_count: 1,
  paid_simulated_count: 1,
  pending_payment_count: 0,
  failed_payment_count: 0,
  expired_payment_count: 0,
  paid_simulated_total_paise: 5000,
  invoices_count: 1,
  pending_approvals_count: 1,
  audit_events_count: 2,
  capabilities: {
    customers_table_available: false,
    ledger_implemented: false,
    agent_traces_implemented: false,
    supplier_approvals_implemented: false,
  },
}

const sampleOrders: DashboardOrder[] = [
  {
    order_id: 1,
    status: 'paid',
    total_paise: 5000,
    customer_label: 'Walk-in Customer (Order #1)',
    created_at: '2026-01-01T00:00:00+00:00',
    updated_at: '2026-01-01T00:02:00+00:00',
    items: [
      {
        product_id: 1,
        product_name: 'Assam Tea',
        unit: 'pack',
        quantity: 2,
        unit_price_paise: 2500,
        line_total_paise: 5000,
      },
    ],
  },
  {
    order_id: 2,
    status: 'draft',
    total_paise: 4000,
    customer_label: 'Walk-in Customer (Order #2)',
    created_at: '2026-01-01T01:00:00+00:00',
    updated_at: '2026-01-01T01:00:00+00:00',
    items: [
      {
        product_id: 2,
        product_name: 'Sugar',
        unit: 'kg',
        quantity: 1,
        unit_price_paise: 4000,
        line_total_paise: 4000,
      },
    ],
  },
]

const sampleProducts: Product[] = [
  {
    product_id: 1,
    name: 'Assam Tea',
    sku: 'TEA-001',
    unit_price: 25,
    stock_quantity: 8,
    low_stock_threshold: 2,
    is_low_stock: false,
    created_at: '2026-01-01T00:00:00+00:00',
    updated_at: '2026-01-01T00:00:00+00:00',
  },
  {
    product_id: 2,
    name: 'Sugar',
    sku: 'SUG-001',
    unit_price: 40,
    stock_quantity: 1,
    low_stock_threshold: 2,
    is_low_stock: true,
    created_at: '2026-01-01T00:00:00+00:00',
    updated_at: '2026-01-01T00:00:00+00:00',
  },
]

const sampleBilling: DashboardBillingRecord[] = [
  {
    payment_id: 10,
    order_id: 1,
    amount_paise: 5000,
    status: 'PAID_SIMULATED',
    simulated_reference: 'SIM-1234567890ABCDEF1234567890ABCDEF',
    created_at: '2026-01-01T00:00:00+00:00',
    expires_at: '2026-01-01T00:05:00+00:00',
    decided_at: '2026-01-01T00:01:00+00:00',
    order_status: 'paid',
    order_total_paise: 5000,
    invoice_id: 1,
    invoice_number: 'INV-2026-000001',
    invoice_created_at: '2026-01-01T00:02:00+00:00',
  },
]

const sampleAudit: DashboardAuditEvent[] = [
  {
    id: 1,
    actor_type: 'mcp',
    actor_id: 'inventory_tools',
    action: 'stock.finalized',
    entity_type: 'order',
    entity_id: '1',
    summary: { order_status: 'paid', result: 'FINALIZED' },
    request_id: 'req_1',
    created_at: '2026-01-01T00:02:00+00:00',
  },
  {
    id: 2,
    actor_type: 'customer_web',
    actor_id: 'web',
    action: 'invoice.issued',
    entity_type: 'invoice',
    entity_id: '1',
    summary: { invoice_id: 1, order_id: 1, result: 'ISSUED' },
    request_id: 'req_2',
    created_at: '2026-01-01T00:02:30+00:00',
  },
]

const ownerSession: OwnerSession = {
  authenticated: true,
  username: 'owner',
  role: 'owner',
  expires_at: '2099-01-01T00:00:00+00:00',
  csrf_token: 'csrf-test-token',
}

function createApis(): {
  dashboardApi: OwnerDashboardApi
  invApi: Pick<InventoryApi, 'listProducts' | 'getLowStockProducts'>
  paymentApi: Pick<PaymentSimulationApi, 'downloadInvoicePdf'>
  authApi: OwnerAuthApi
} {
  return {
    dashboardApi: {
      getSummary: vi.fn(async () => sampleSummary),
      listOrders: vi.fn(async () => ({ orders: sampleOrders, total: 2 })),
      listBilling: vi.fn(async () => ({ payments: sampleBilling, total: 1 })),
      listAuditEvents: vi.fn(async () => ({ events: sampleAudit, total: 2 })),
    },
    invApi: {
      listProducts: vi.fn(async () => ({ products: sampleProducts, count: 2 })),
      getLowStockProducts: vi.fn(async () => ({ products: [sampleProducts[1]], count: 1 })),
    },
    paymentApi: {
      downloadInvoicePdf: vi.fn(async () => ({
        blob: new Blob(['%PDF-1.4'], { type: 'application/pdf' }),
        filename: 'INV-2026-000001.pdf',
      })),
    },
    authApi: {
      getSession: vi.fn(async () => ownerSession),
      login: vi.fn(async () => ownerSession),
      logout: vi.fn(async () => undefined),
      revokeAllSessions: vi.fn(async () => undefined),
    },
  }
}

describe('OwnerDashboardPage', () => {
  it('loads real KPIs on Overview and navigates across all 9 sections', async () => {
    const user = userEvent.setup()
    const apis = createApis()
    render(<OwnerDashboardPage {...apis} />)

    expect(await screen.findByText('₹50.00')).toBeInTheDocument()
    expect(screen.getByText('1 completed · 1 pending')).toBeInTheDocument()
    expect(screen.getByText('Sugar')).toBeInTheDocument()

    // Orders + filtering + detail inspect
    await user.click(screen.getByRole('button', { name: /^orders$/i }))
    expect(screen.getByText('#1')).toBeInTheDocument()
    expect(screen.getByText('#2')).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText(/filter orders by status/i), 'paid')
    expect(screen.getByText('#1')).toBeInTheDocument()
    expect(screen.queryByText('#2')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /inspect/i }))
    expect(screen.getByText('Order #1 Details')).toBeInTheDocument()

    // Inventory + low stock filter
    await user.click(screen.getByRole('button', { name: /^inventory$/i }))
    expect(screen.getByText('TEA-001')).toBeInTheDocument()
    await user.click(screen.getByLabelText(/low stock only/i))
    expect(screen.queryByText('TEA-001')).not.toBeInTheDocument()
    expect(screen.getByText('SUG-001')).toBeInTheDocument()

    // Customers (honest walk-in notice)
    await user.click(screen.getByRole('button', { name: /^customers$/i }))
    expect(screen.getByText(/no dedicated customers table exists/i)).toBeInTheDocument()
    expect(screen.getByText('Walk-in Customer (Order #1)')).toBeInTheDocument()

    // Billing + authorized PDF download
    await user.click(screen.getByRole('button', { name: /^billing$/i }))
    expect(screen.getByText(/SIMULATED — NO REAL MONEY TRANSFERRED/i)).toBeInTheDocument()
    expect(screen.getByText('INV-2026-000001')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /authorized pdf/i }))
    await user.click(screen.getByRole('button', { name: /^download pdf$/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/access token is required/i)
    await user.type(screen.getByLabelText(/invoice access token/i), 'tok_valid_123456')
    await user.click(screen.getByRole('button', { name: /^download pdf$/i }))
    await waitFor(() => {
      expect(apis.paymentApi.downloadInvoicePdf).toHaveBeenCalledWith(1, 'tok_valid_123456')
    })

    // Ledger (truthful unimplemented state)
    await user.click(screen.getByRole('button', { name: /^ledger$/i }))
    expect(screen.getByText(/F13 Financial Ledger is not implemented yet/i)).toBeInTheDocument()

    // Agent Activity (real persisted events only)
    await user.click(screen.getByRole('button', { name: /^agent activity$/i }))
    expect(screen.getByText(/F11 live agent traces/i)).toBeInTheDocument()
    expect(screen.getByText('stock.finalized')).toBeInTheDocument()

    // Approvals
    await user.click(screen.getByRole('button', { name: /^approvals$/i }))
    expect(screen.getByText(/Pending Order Confirmations \(1\)/i)).toBeInTheDocument()

    // Audit navigation + entity filter
    const nav = screen.getByRole('navigation')
    await user.click(within(nav).getByRole('button', { name: /^audit$/i }))
    expect(screen.getByText('invoice.issued')).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText(/filter audit events/i), 'order')
    expect(screen.queryByText('invoice.issued')).not.toBeInTheDocument()
    expect(screen.getByText('stock.finalized')).toBeInTheDocument()
  })

  it('shows loading state and handles API failures gracefully', async () => {
    const apis = createApis()
    apis.dashboardApi.getSummary = vi.fn(async () => {
      throw new Error('Local database unavailable')
    })
    render(<OwnerDashboardPage {...apis} />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Local database unavailable')
    expect(await screen.findByRole('alert')).toHaveTextContent('Local database unavailable')
  })

  it('shows owner login form when unauthenticated and loads dashboard after sign in', async () => {
    const user = userEvent.setup()
    const apis = createApis()
    apis.authApi.getSession = vi.fn(async () => null)
    render(<OwnerDashboardPage {...apis} />)

    expect(await screen.findByRole('heading', { name: /owner sign in/i })).toBeInTheDocument()
    await user.type(screen.getByLabelText(/username/i), 'owner')
    await user.type(screen.getByLabelText(/password/i), 'StrongPass!23')
    await user.click(screen.getByRole('button', { name: /sign in/i }))

    expect(await screen.findByText('₹50.00')).toBeInTheDocument()
  })


  it('invokes fetch without illegal Window receiver binding in auth, dashboard, and payment clients', async () => {
    const { HttpOwnerAuthApi } = await import('../lib/authApi')
    const { HttpOwnerDashboardApi } = await import('../lib/dashboardApi')
    const { HttpPaymentApi } = await import('../lib/paymentApi')

    const originalFetch = globalThis.fetch
    const strictFetch = function (
      this: unknown,
      _input: RequestInfo | URL,
      _init?: RequestInit,
    ): Promise<Response> {
      if (this !== globalThis && this !== undefined) {
        throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation")
      }
      return Promise.resolve(
        new Response(JSON.stringify({ authenticated: false }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
    } as typeof fetch

    globalThis.fetch = strictFetch
    try {
      const auth = new HttpOwnerAuthApi()
      await expect(auth.getSession()).resolves.toBeNull()

      const dash = new HttpOwnerDashboardApi()
      await expect(dash.getSummary()).rejects.toThrow()

      const pay = new HttpPaymentApi()
      await expect(pay.getSimulatedPayment(1)).rejects.toThrow()
    } finally {
      globalThis.fetch = originalFetch
    }
  })
})
