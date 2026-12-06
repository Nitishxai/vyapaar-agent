import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CustomerChatPage } from '../pages/CustomerChatPage'
import type { CustomerChatApi, OrderDraftResult } from '../types/orders'
import {
  PaymentApiError,
  type InvoiceMetadata,
  type PaymentSimulationApi,
  type SimulatedPaymentSession,
} from '../types/payments'

const draftOrder = {
  order_id: 7,
  status: 'draft' as const,
  total_paise: 2500,
  items: [
    {
      product_id: 3,
      product_name: 'Tea',
      unit: 'pack' as const,
      quantity: 2,
      unit_price_paise: 1250,
      line_total_paise: 2500,
    },
  ],
  created_at: '2026-01-01T00:00:00+00:00',
  updated_at: '2026-01-01T00:00:00+00:00',
}

const confirmedOrder = { ...draftOrder, status: 'confirmed' as const }
const pendingSession: SimulatedPaymentSession = {
  id: 11,
  order_id: 7,
  amount_paise: 2500,
  status: 'PENDING',
  simulated_reference: 'SIM-1234567890ABCDEF1234567890ABCDEF',
  created_at: '2026-01-01T00:00:00+00:00',
  expires_at: '2099-01-01T00:05:00+00:00',
  decided_at: null,
  demo_mode_active: true,
  simulation_action_token: 'a'.repeat(32),
}

const paidSession: SimulatedPaymentSession = {
  ...pendingSession,
  status: 'PAID_SIMULATED',
  decided_at: '2026-01-01T00:01:00+00:00',
  simulation_action_token: null,
}

const invoiceMeta: InvoiceMetadata = {
  invoice_id: 1,
  invoice_number: 'INV-2026-000007',
  order_id: 7,
  payment_id: 11,
  subtotal_paise: 2500,
  tax_paise: 0,
  total_paise: 2500,
  shop_name: 'Vyapaar Agent',
  customer_name: 'Walk-in Customer (Order #7)',
  payment_status: 'PAID_SIMULATED',
  payment_reference: paidSession.simulated_reference,
  created_at: '2026-01-01T00:02:00+00:00',
  invoice_access_token: 'tok_' + 'b'.repeat(32),
  token_expires_at: '2099-01-01T00:15:00+00:00',
}

async function advanceToPaidOrder(
  user: ReturnType<typeof userEvent.setup>,
  paymentApi: PaymentSimulationApi,
) {
  const chatApi: CustomerChatApi = {
    parseCustomerOrder: vi.fn(),
    createOrderDraft: vi.fn(async (): Promise<OrderDraftResult> => ({
      status: 'draft',
      order: draftOrder,
      unresolved_items: [],
      message: 'Draft created',
      replayed: false,
    })),
    confirmOrder: vi.fn(async () => ({ order: confirmedOrder, replayed: false })),
    releaseOrderReservation: vi.fn(),
  }

  render(<CustomerChatPage api={chatApi} paymentApi={paymentApi} />)

  await user.type(screen.getByLabelText(/your order/i), '2 packs tea')
  await user.click(screen.getByRole('button', { name: /send order/i }))

  await screen.findByText(/confirm order/i)
  await user.click(screen.getByRole('checkbox'))
  await user.click(screen.getByRole('button', { name: /confirm order/i }))

  await user.click(await screen.findByRole('button', { name: /simulate success/i }))
  await screen.findByText(/success is recorded as a simulation only/i)
  await user.click(screen.getByRole('button', { name: /return to order/i }))
}

describe('Customer invoice download UI', () => {
  it('shows invoice reference and downloads PDF once when eligible', async () => {
    const user = userEvent.setup()
    let resolveDownload: ((value: { blob: Blob; filename: string }) => void) | undefined
    const downloadSpy = vi.fn(
      () => new Promise<{ blob: Blob; filename: string }>((resolve) => {
        resolveDownload = resolve
      }),
    )
    const paymentApi: PaymentSimulationApi = {
      createSimulatedPayment: vi.fn(async () => pendingSession),
      getSimulatedPayment: vi.fn(async () => paidSession),
      completeSimulatedPayment: vi.fn(async () => paidSession),
      issueOrGetInvoice: vi.fn(async () => invoiceMeta),
      downloadInvoicePdf: downloadSpy,
    }

    await advanceToPaidOrder(user, paymentApi)

    expect(await screen.findByText('INV-2026-000007')).toBeInTheDocument()
    const downloadButton = screen.getByRole('button', { name: /download invoice pdf/i })
    await user.click(downloadButton)
    await user.click(downloadButton)

    expect(downloadSpy).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: /preparing pdf invoice/i })).toBeDisabled()

    if (resolveDownload) resolveDownload({
      blob: new Blob(['%PDF-1.4'], { type: 'application/pdf' }),
      filename: 'INV-2026-000007.pdf',
    })

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /download invoice pdf/i })).toBeEnabled()
    })
  })

  it('does not show a working download button when invoice endpoint rejects eligibility', async () => {
    const user = userEvent.setup()
    const paymentApi: PaymentSimulationApi = {
      createSimulatedPayment: vi.fn(async () => pendingSession),
      getSimulatedPayment: vi.fn(async () => paidSession),
      completeSimulatedPayment: vi.fn(async () => paidSession),
      issueOrGetInvoice: vi.fn(async () => {
        throw new PaymentApiError('ORDER_NOT_FINALIZED', 'Stock is not finalized yet.')
      }),
      downloadInvoicePdf: vi.fn(),
    }

    await advanceToPaidOrder(user, paymentApi)

    expect(await screen.findByRole('alert')).toHaveTextContent('Stock is not finalized yet.')
    expect(screen.queryByRole('button', { name: /download invoice pdf/i })).not.toBeInTheDocument()
  })

  it('shows clear download error when PDF download fails', async () => {
    const user = userEvent.setup()
    const paymentApi: PaymentSimulationApi = {
      createSimulatedPayment: vi.fn(async () => pendingSession),
      getSimulatedPayment: vi.fn(async () => paidSession),
      completeSimulatedPayment: vi.fn(async () => paidSession),
      issueOrGetInvoice: vi.fn(async () => invoiceMeta),
      downloadInvoicePdf: vi.fn(async () => {
        throw new PaymentApiError('INVOICE_SERVICE_UNAVAILABLE', 'Could not download invoice PDF.')
      }),
    }

    await advanceToPaidOrder(user, paymentApi)

    const downloadButton = await screen.findByRole('button', { name: /download invoice pdf/i })
    await user.click(downloadButton)

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not download invoice PDF.')
  })
})
