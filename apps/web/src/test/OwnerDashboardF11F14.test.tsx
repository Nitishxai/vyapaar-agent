import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { OwnerDashboardPage } from '../pages/OwnerDashboardPage'
import type { OwnerAuthApi } from '../lib/authApi'
import type { OwnerDashboardApi } from '../types/dashboard'

describe('OwnerDashboardPage F11-F14 features', () => {
  it('renders F11 agent runs/steps, F12 approvals, F13 udhaar customers & ledger, and F14 BI summary', async () => {
    const user = userEvent.setup()

    const mockAuthApi: OwnerAuthApi = {
      getSession: vi.fn().mockResolvedValue({
        authenticated: true,
        username: 'owner',
        role: 'owner',
        expires_at: '2026-12-31T00:00:00Z',
        csrf_token: 'csrf-123',
      }),
      login: vi.fn(),
      logout: vi.fn().mockResolvedValue(undefined),
      revokeAllSessions: vi.fn().mockResolvedValue({ revoked_count: 1 }),
    }

    const mockDashboardApi: OwnerDashboardApi = {
      getSummary: vi.fn().mockResolvedValue({
        total_orders: 2,
        completed_orders: 1,
        pending_orders: 1,
        draft_orders: 1,
        confirmed_orders: 0,
        cancelled_orders: 0,
        total_products: 3,
        low_stock_count: 1,
        paid_simulated_count: 1,
        pending_payment_count: 0,
        failed_payment_count: 0,
        expired_payment_count: 0,
        paid_simulated_total_paise: 15000,
        invoices_count: 1,
        pending_approvals_count: 1,
        audit_events_count: 2,
        capabilities: {
          customers_table_available: true,
          ledger_implemented: true,
          agent_traces_implemented: true,
          supplier_approvals_implemented: true,
        },
      }),
      listOrders: vi.fn().mockResolvedValue({ orders: [], total: 0 }),
      listBilling: vi.fn().mockResolvedValue({ payments: [], total: 0 }),
      listAuditEvents: vi.fn().mockResolvedValue({ events: [], total: 0 }),
      listAgentRuns: vi.fn().mockResolvedValue({
        runs: [
          {
            run_id: 'run_abc',
            correlation_id: 'corr_abc',
            trigger_source: 'mcp_tool',
            operation_name: 'create_order_draft',
            actor_type: 'mcp',
            actor_id: 'order_tools',
            status: 'completed',
            error_code: null,
            error_summary: null,
            started_at: '2026-12-07T10:00:00Z',
            completed_at: '2026-12-07T10:00:01Z',
            duration_ms: 42,
            step_count: 1,
          },
        ],
        count: 1,
      }),
      getAgentRun: vi.fn().mockResolvedValue({
        run_id: 'run_abc',
        correlation_id: 'corr_abc',
        trigger_source: 'mcp_tool',
        operation_name: 'create_order_draft',
        actor_type: 'mcp',
        actor_id: 'order_tools',
        status: 'completed',
        error_code: null,
        error_summary: null,
        started_at: '2026-12-07T10:00:00Z',
        completed_at: '2026-12-07T10:00:01Z',
        duration_ms: 42,
        steps: [
          {
            step_id: 1,
            run_id: 'run_abc',
            step_seq: 1,
            step_name: 'ollama_parse_order',
            component: 'ollama_parser',
            status: 'completed',
            summary: { parse_status: 'parsed' },
            error_code: null,
            error_summary: null,
            started_at: '2026-12-07T10:00:00Z',
            completed_at: '2026-12-07T10:00:01Z',
            duration_ms: 35,
          },
        ],
      }),
      listApprovals: vi.fn().mockResolvedValue({
        recommendations: [
          {
            product_id: 1,
            product_name: 'Tea',
            sku: 'TEA-001',
            unit: 'pack',
            stock_quantity: 2,
            low_stock_threshold: 5,
            recommended_qty: 8,
            estimated_unit_cost_paise: 5000,
            estimated_total_paise: 40000,
          },
        ],
        reorders: [
          {
            reorder_id: 10,
            product_id: 1,
            product_name_snapshot: 'Tea',
            sku_snapshot: 'TEA-001',
            supplier_name: 'Assam Distributors',
            current_stock_snapshot: 2,
            low_stock_threshold_snapshot: 5,
            recommended_qty: 8,
            estimated_unit_cost_paise: 5000,
            estimated_total_paise: 40000,
            status: 'pending_approval',
            idempotency_key: 'key-1',
            notes: '',
            expires_at: '2026-12-10T00:00:00Z',
            decided_by: null,
            decision_note: null,
            decided_at: null,
            created_at: '2026-12-07T10:00:00Z',
            updated_at: '2026-12-07T10:00:00Z',
          },
        ],
        total: 1,
      }),
      decideApproval: vi.fn().mockResolvedValue({} as never),
      listCustomers: vi.fn().mockResolvedValue({
        customers: [
          {
            customer_id: 5,
            name: 'Ramesh Sharma',
            phone: '9999900000',
            credit_limit_paise: 50000,
            outstanding_paise: 12000,
            is_active: true,
            is_overdue: true,
            overdue_entries_count: 1,
            notes: '',
            created_at: '2026-12-07T10:00:00Z',
            updated_at: '2026-12-07T10:00:00Z',
          },
        ],
        total: 1,
      }),
      listLedger: vi.fn().mockResolvedValue({
        entries: [
          {
            entry_id: 9,
            customer_id: 5,
            customer_name: 'Ramesh Sharma',
            order_id: null,
            entry_type: 'debit',
            amount_paise: 12000,
            balance_after_paise: 12000,
            due_date: '2026-12-01',
            repayment_method: null,
            status: 'open',
            idempotency_key: 'udhaar-1',
            approved_by: 'owner',
            notes: 'Ration',
            created_at: '2026-12-07T10:00:00Z',
          },
        ],
        total: 1,
      }),
      getBusinessSummary: vi.fn().mockResolvedValue({
        date_utc: '2026-12-07',
        generated_at: '2026-12-07T10:00:00Z',
        orders: {
          total_orders: 2,
          draft_orders: 1,
          confirmed_orders: 0,
          completed_orders: 1,
          cancelled_orders: 0,
          paid_orders_total_paise: 15000,
          today_orders: 2,
          today_paid_total_paise: 15000,
        },
        payments: {
          paid_simulated_count: 1,
          paid_simulated_total_paise: 15000,
          pending_payment_count: 0,
          failed_payment_count: 0,
        },
        inventory: {
          total_products: 3,
          low_stock_count: 1,
          inventory_valuation_paise: 85000,
        },
        supplier_approvals: {
          pending_supplier_approvals: 1,
          approved_supplier_reorders: 0,
        },
        udhaar: {
          customers_count: 1,
          total_outstanding_paise: 12000,
          overdue_customers_count: 1,
        },
        daily_breakdown: [],
      }),
      explainBusinessSummary: vi.fn().mockResolvedValue({
        summary: {
          date_utc: '2026-12-07',
          generated_at: '2026-12-07T10:00:00Z',
          orders: { total_orders: 2, draft_orders: 1, confirmed_orders: 0, completed_orders: 1, cancelled_orders: 0, paid_orders_total_paise: 15000, today_orders: 2, today_paid_total_paise: 15000 },
          payments: { paid_simulated_count: 1, paid_simulated_total_paise: 15000, pending_payment_count: 0, failed_payment_count: 0 },
          inventory: { total_products: 3, low_stock_count: 1, inventory_valuation_paise: 85000 },
          supplier_approvals: { pending_supplier_approvals: 1, approved_supplier_reorders: 0 },
          udhaar: { customers_count: 1, total_outstanding_paise: 12000, overdue_customers_count: 1 },
          daily_breakdown: [],
        },
        explanation: {
          available: true,
          model: 'llama3.2:3b',
          narrative: 'Today paid orders total 15000 paise.',
          reason: null,
        },
      }),
    }

    const mockInvApi = {
      listProducts: vi.fn().mockResolvedValue({ products: [], count: 0 }),
      getLowStockProducts: vi.fn().mockResolvedValue({ products: [], count: 0 }),
    }

    render(
      <OwnerDashboardPage
        authApi={mockAuthApi}
        dashboardApi={mockDashboardApi}
        invApi={mockInvApi}
      />,
    )

    // F14 Business Intelligence on Overview
    await waitFor(() => {
      expect(screen.getByText(/Business Intelligence Summary/i)).toBeInTheDocument()
    })
    await user.click(screen.getByRole('button', { name: /Generate Local AI Summary/i }))
    await waitFor(() => {
      expect(screen.getByText(/Today paid orders total 15000 paise/i)).toBeInTheDocument()
    })

    // F11 Agent Activity
    await user.click(screen.getByRole('button', { name: /^agent activity$/i }))
    expect(screen.getByText('create_order_draft')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Steps \(1\)/i }))
    await waitFor(() => {
      expect(screen.getByText('ollama_parse_order')).toBeInTheDocument()
    })

    // F12 Approvals
    await user.click(screen.getByRole('button', { name: /^approvals$/i }))
    expect(screen.getByText(/Assam Distributors/i)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Approve$/i }))
    expect(mockDashboardApi.decideApproval).toHaveBeenCalledWith(10, 'approved')

    // F13 Customers & Ledger
    await user.click(screen.getByRole('button', { name: /^customers$/i }))
    expect(screen.getByText('Ramesh Sharma')).toBeInTheDocument()
    expect(screen.getByText('Overdue')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /^ledger$/i }))
    expect(screen.getByText(/Udhaar & Credit Ledger/i)).toBeInTheDocument()
  })
})
