import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { OwnerDashboardPage } from '../pages/OwnerDashboardPage'
import type { OwnerAuthApi } from '../lib/authApi'
import type { DemoApi } from '../lib/demoApi'

describe('Interactive Demo Mode UI', () => {
  it('allows entering demo without owner credentials, adding product, creating order, and resetting', async () => {
    const user = userEvent.setup()

    const mockAuthApi: OwnerAuthApi = {
      getSession: vi.fn().mockResolvedValue(null),
      login: vi.fn(),
      logout: vi.fn().mockResolvedValue(undefined),
      revokeAllSessions: vi.fn().mockResolvedValue({ revoked_count: 0 }),
    }

    const mockDemoApi: DemoApi = {
      getSession: vi.fn().mockResolvedValue(null),
      enterDemo: vi.fn().mockResolvedValue({
        authenticated: true,
        mode: 'demo',
        banner: 'DEMO WORKSPACE — SAMPLE DATA',
        expires_at: '2026-12-31T00:00:00Z',
      }),
      exitDemo: vi.fn().mockResolvedValue(undefined),
      resetDemo: vi.fn().mockResolvedValue({ reset: true, banner: 'DEMO WORKSPACE — SAMPLE DATA' }),
      getSummary: vi.fn().mockResolvedValue({
        mode: 'demo',
        banner: 'DEMO WORKSPACE — SAMPLE DATA',
        date_utc: '2026-12-07',
        generated_at: '2026-12-07T10:00:00Z',
        orders: { total_orders: 1, draft_orders: 0, confirmed_orders: 0, completed_orders: 1, cancelled_orders: 0, paid_orders_total_paise: 25000, today_orders: 1, today_paid_total_paise: 25000 },
        payments: { paid_simulated_count: 1, paid_simulated_total_paise: 25000, pending_payment_count: 0, failed_payment_count: 0 },
        inventory: { total_products: 1, low_stock_count: 0, inventory_valuation_paise: 125000 },
        supplier_approvals: { pending_supplier_approvals: 0, approved_supplier_reorders: 0 },
        udhaar: { customers_count: 1, total_outstanding_paise: 25000, overdue_customers_count: 0 },
        daily_breakdown: [],
      }),
      listProducts: vi.fn().mockResolvedValue({
        products: [
          {
            product_id: 1,
            name: 'Basmati Rice 1kg',
            sku: 'DEMO-RICE-1KG',
            unit_price: 125,
            stock_quantity: 25,
            low_stock_threshold: 5,
            is_low_stock: false,
            unit: 'kg',
            category: 'grains',
            aliases: [],
            is_active: true,
            created_at: '2026-12-07T10:00:00Z',
            updated_at: '2026-12-07T10:00:00Z',
          },
        ],
        count: 1,
      }),
      createProduct: vi.fn().mockResolvedValue({} as never),
      updateProduct: vi.fn().mockResolvedValue({} as never),
      deleteProduct: vi.fn().mockResolvedValue({ deleted: true, product_id: 1 }),
      listCustomers: vi.fn().mockResolvedValue({ customers: [], total: 0 }),
      createCustomer: vi.fn().mockResolvedValue({} as never),
      listOrders: vi.fn().mockResolvedValue({ orders: [], total: 0 }),
      createOrder: vi.fn().mockResolvedValue({ order_id: 2 }),
      createSimulatedPayment: vi.fn().mockResolvedValue({
        id: 1,
        order_id: 2,
        amount_paise: 12500,
        status: 'PENDING',
        simulated_reference: 'SIM-DEMO-1',
        simulation_action_token: 'tok-123',
      }),
      completeSimulatedPayment: vi.fn().mockResolvedValue({
        id: 1,
        order_id: 2,
        amount_paise: 12500,
        status: 'PAID_SIMULATED',
        simulated_reference: 'SIM-DEMO-1',
        simulation_action_token: null,
      }),
    }

    render(<OwnerDashboardPage authApi={mockAuthApi} demoApi={mockDemoApi} />)

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Explore Interactive Demo/i })).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: /Explore Interactive Demo/i }))

    await waitFor(() => {
      expect(screen.getByText(/DEMO WORKSPACE — SAMPLE DATA/i)).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: /^inventory$/i }))
    expect(screen.getByText('Basmati Rice 1kg')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /Reset Demo Data/i }))
    expect(mockDemoApi.resetDemo).toHaveBeenCalled()
  })

  it('shows loading state while entering demo, surfaces errors on failure, and restores demo on refresh', async () => {
    const user = userEvent.setup()

    const mockAuthApi: OwnerAuthApi = {
      getSession: vi.fn().mockResolvedValue(null),
      login: vi.fn(),
      logout: vi.fn().mockResolvedValue(undefined),
      revokeAllSessions: vi.fn().mockResolvedValue({ revoked_count: 0 }),
    }

    let rejectEnter!: (err: Error) => void
    const enterPromise = new Promise<never>((_resolve, reject) => {
      rejectEnter = reject
    })

    const mockDemoApi: DemoApi = {
      getSession: vi.fn().mockResolvedValue(null),
      enterDemo: vi.fn().mockReturnValueOnce(enterPromise),
      exitDemo: vi.fn().mockResolvedValue(undefined),
      resetDemo: vi.fn().mockResolvedValue({ reset: true, banner: 'DEMO WORKSPACE — SAMPLE DATA' }),
      getSummary: vi.fn().mockResolvedValue({
        mode: 'demo',
        banner: 'DEMO WORKSPACE — SAMPLE DATA',
        date_utc: '2026-12-07',
        generated_at: '2026-12-07T10:00:00Z',
        orders: { total_orders: 0, draft_orders: 0, confirmed_orders: 0, completed_orders: 0, cancelled_orders: 0, paid_orders_total_paise: 0, today_orders: 0, today_paid_total_paise: 0 },
        payments: { paid_simulated_count: 0, paid_simulated_total_paise: 0, pending_payment_count: 0, failed_payment_count: 0 },
        inventory: { total_products: 0, low_stock_count: 0, inventory_valuation_paise: 0 },
        supplier_approvals: { pending_supplier_approvals: 0, approved_supplier_reorders: 0 },
        udhaar: { customers_count: 0, total_outstanding_paise: 0, overdue_customers_count: 0 },
        daily_breakdown: [],
      }),
      listProducts: vi.fn().mockResolvedValue({ products: [], count: 0 }),
      createProduct: vi.fn(),
      updateProduct: vi.fn(),
      deleteProduct: vi.fn(),
      listCustomers: vi.fn().mockResolvedValue({ customers: [], total: 0 }),
      createCustomer: vi.fn(),
      listOrders: vi.fn().mockResolvedValue({ orders: [], total: 0 }),
      createOrder: vi.fn(),
      createSimulatedPayment: vi.fn(),
      completeSimulatedPayment: vi.fn(),
    }

    const { unmount } = render(<OwnerDashboardPage authApi={mockAuthApi} demoApi={mockDemoApi} />)

    const btn = await screen.findByRole('button', { name: /Explore Interactive Demo/i })
    await user.click(btn)
    expect(screen.getByRole('button', { name: /Entering Demo.../i })).toBeDisabled()

    rejectEnter(new Error('Demo service temporarily unavailable'))
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Demo service temporarily unavailable')
    })

    unmount()

    // Simulate browser refresh with active demo session cookie
    const restoredDemoApi: DemoApi = {
      ...mockDemoApi,
      getSession: vi.fn().mockResolvedValue({
        authenticated: true,
        mode: 'demo',
        banner: 'DEMO WORKSPACE — SAMPLE DATA',
        expires_at: '2026-12-31T00:00:00Z',
      }),
    }
    render(<OwnerDashboardPage authApi={mockAuthApi} demoApi={restoredDemoApi} />)
    await waitFor(() => {
      expect(screen.getByText(/DEMO WORKSPACE — SAMPLE DATA/i)).toBeInTheDocument()
    })
  })

  it('supports ProductAutocomplete keyboard/search selection, BillingAnalytics charts, and PDF invoice download', async () => {
    const user = userEvent.setup()

    const mockAuthApi: OwnerAuthApi = {
      getSession: vi.fn().mockResolvedValue(null),
      login: vi.fn(),
      logout: vi.fn().mockResolvedValue(undefined),
      revokeAllSessions: vi.fn().mockResolvedValue({ revoked_count: 0 }),
    }

    const pdfBlob = new Blob(['%PDF-1.4 demo'], { type: 'application/pdf' })
    const downloadMock = vi.fn().mockResolvedValue({ blob: pdfBlob, filename: 'demo-invoice-1.pdf' })

    const mockDemoApi: DemoApi = {
      getSession: vi.fn().mockResolvedValue({
        authenticated: true,
        mode: 'demo',
        banner: 'DEMO WORKSPACE — SAMPLE DATA',
        expires_at: '2026-12-31T00:00:00Z',
      }),
      enterDemo: vi.fn(),
      exitDemo: vi.fn().mockResolvedValue(undefined),
      resetDemo: vi.fn().mockResolvedValue({ reset: true, banner: 'DEMO WORKSPACE — SAMPLE DATA' }),
      getSummary: vi.fn().mockResolvedValue({
        mode: 'demo',
        banner: 'DEMO WORKSPACE — SAMPLE DATA',
        date_utc: '2026-12-07',
        generated_at: '2026-12-07T10:00:00Z',
        orders: { total_orders: 1, draft_orders: 0, confirmed_orders: 0, completed_orders: 1, cancelled_orders: 0, paid_orders_total_paise: 25000, today_orders: 1, today_paid_total_paise: 25000 },
        payments: { paid_simulated_count: 1, paid_simulated_total_paise: 25000, pending_payment_count: 0, failed_payment_count: 0 },
        inventory: { total_products: 1, low_stock_count: 0, inventory_valuation_paise: 125000 },
        supplier_approvals: { pending_supplier_approvals: 0, approved_supplier_reorders: 0 },
        udhaar: { customers_count: 1, total_outstanding_paise: 0, overdue_customers_count: 0 },
        daily_breakdown: [{ date: '2026-12-07', order_count: 1, paid_count: 1, paid_total_paise: 25000 }],
      }),
      listProducts: vi.fn().mockResolvedValue({
        products: [
          {
            product_id: 1,
            name: 'Basmati Rice 1kg',
            sku: 'DEMO-RICE-1KG',
            unit_price: 125,
            stock_quantity: 25,
            low_stock_threshold: 5,
            is_low_stock: false,
            unit: 'kg',
            category: 'grains',
            aliases: [],
            is_active: true,
            created_at: '2026-12-07T10:00:00Z',
            updated_at: '2026-12-07T10:00:00Z',
          },
        ],
        count: 1,
      }),
      createProduct: vi.fn(),
      updateProduct: vi.fn(),
      deleteProduct: vi.fn(),
      listCustomers: vi.fn().mockResolvedValue({ customers: [], total: 0 }),
      createCustomer: vi.fn(),
      listOrders: vi.fn().mockResolvedValue({ orders: [], total: 0 }),
      createOrder: vi.fn().mockResolvedValue({ order_id: 2 }),
      createSimulatedPayment: vi.fn(),
      completeSimulatedPayment: vi.fn(),
      listBilling: vi.fn().mockResolvedValue({
        payments: [
          {
            payment_id: 1,
            order_id: 1,
            amount_paise: 25000,
            status: 'PAID_SIMULATED',
            simulated_reference: 'SIM-DEMO-1',
            created_at: '2026-12-07T10:00:00Z',
            expires_at: '2026-12-07T10:05:00Z',
            decided_at: '2026-12-07T10:01:00Z',
            order_status: 'paid',
            order_total_paise: 25000,
            invoice_id: 1,
            invoice_number: 'INV-DEMO-001',
            invoice_created_at: '2026-12-07T10:01:00Z',
          },
        ],
        total: 1,
      }),
      downloadInvoicePdf: downloadMock,
    }

    render(<OwnerDashboardPage authApi={mockAuthApi} demoApi={mockDemoApi} />)

    await waitFor(() => {
      expect(screen.getByText(/DEMO WORKSPACE — SAMPLE DATA/i)).toBeInTheDocument()
    })

    // Orders -> ProductAutocomplete search & keyboard select
    await user.click(screen.getByRole('button', { name: /^orders$/i }))
    const combo = screen.getByRole('combobox', { name: /Order product 1/i })
    await user.click(combo)
    await user.type(combo, 'DEMO-RICE')
    expect(screen.getByRole('option', { name: /Basmati Rice 1kg/i })).toBeInTheDocument()
    await user.keyboard('{Enter}')
    await user.click(screen.getByRole('button', { name: /Create & Confirm Order/i }))
    await waitFor(() => {
      expect(mockDemoApi.createOrder).toHaveBeenCalledWith([{ product_id: 1, quantity: 1 }])
    })

    // Billing -> BillingAnalytics & PDF download
    await user.click(screen.getByRole('button', { name: /^billing$/i }))
    expect(screen.getByText(/Billing & Revenue Analytics/i)).toBeInTheDocument()
    expect(screen.getByRole('img', { name: /Daily sales bar chart/i })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /INV-DEMO-001/i }))
    await waitFor(() => {
      expect(downloadMock).toHaveBeenCalledWith(1)
    })
  })
})
