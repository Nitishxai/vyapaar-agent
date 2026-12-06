import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { InventoryApiError } from '../lib/mcpInventoryApi'
import { CustomerChatPage } from '../pages/CustomerChatPage'
import {
  OrderResponseValidationError,
  type CustomerChatApi,
  type OrderActionResult,
  type OrderDraftResult,
  type OrderParseOutput,
} from '../types/orders'
import type {
  PaymentSimulationApi,
  SimulatedPaymentSession,
} from '../types/payments'

const draftOrder = {
  order_id: 7,
  status: 'draft' as const,
  total_paise: 369,
  items: [
    {
      product_id: 3,
      product_name: 'chawal',
      unit: 'kg' as const,
      quantity: 2,
      unit_price_paise: 123,
      line_total_paise: 246,
    },
    {
      product_id: 5,
      product_name: 'Maggi',
      unit: null,
      quantity: 1,
      unit_price_paise: 123,
      line_total_paise: 123,
    },
  ],
  created_at: '2026-01-01T00:00:00+00:00',
  updated_at: '2026-01-01T00:00:00+00:00',
}

const confirmedOrder = { ...draftOrder, status: 'confirmed' as const }
const cancelledOrder = { ...draftOrder, status: 'cancelled' as const }

const draftOutput: OrderDraftResult = {
  status: 'draft',
  order: draftOrder,
  unresolved_items: [],
  message: 'Order draft created. Review the catalogue-priced items before confirming.',
  replayed: false,
}

const pendingPayment: SimulatedPaymentSession = {
  id: 11,
  order_id: 7,
  amount_paise: 369,
  status: 'PENDING',
  simulated_reference: 'SIM-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA',
  created_at: '2026-01-01T00:00:00+00:00',
  expires_at: '2030-01-01T00:00:00+00:00',
  decided_at: null,
  demo_mode_active: true,
  simulation_action_token: 'a'.repeat(43),
}

const clarificationOutput: OrderDraftResult = {
  status: 'needs_clarification',
  order: null,
  unresolved_items: [{ product_name: 'unknown tea', reason: 'unknown' }],
  message: 'Some requested products could not be matched uniquely to the catalogue.',
  replayed: false,
}

function createApi(
  implementation: (orderText: string, idempotencyKey: string) => Promise<OrderDraftResult>,
): CustomerChatApi & {
  createOrderDraft: ReturnType<typeof vi.fn>
  confirmOrder: ReturnType<typeof vi.fn>
  releaseOrderReservation: ReturnType<typeof vi.fn>
  parseCustomerOrder: ReturnType<typeof vi.fn>
} {
  return {
    parseCustomerOrder: vi.fn(async (): Promise<OrderParseOutput> => ({
      status: 'needs_clarification',
      items: [],
      message: 'Clarification required.',
    })),
    createOrderDraft: vi.fn(implementation),
    confirmOrder: vi.fn(async (): Promise<OrderActionResult> => ({
      order: confirmedOrder,
      replayed: false,
    })),
    releaseOrderReservation: vi.fn(async (): Promise<OrderActionResult> => ({
      order: cancelledOrder,
      replayed: false,
    })),
  }
}

function createPaymentApi(): PaymentSimulationApi & {
  createSimulatedPayment: ReturnType<typeof vi.fn>
  getSimulatedPayment: ReturnType<typeof vi.fn>
  completeSimulatedPayment: ReturnType<typeof vi.fn>
} {
  return {
    createSimulatedPayment: vi.fn(async (orderId: number) => ({
      ...pendingPayment,
      order_id: orderId,
    })),
    getSimulatedPayment: vi.fn(async () => pendingPayment),
    completeSimulatedPayment: vi.fn(async (
      _paymentId: number,
      orderId: number,
      action: 'success' | 'failure',
    ) => ({
      ...pendingPayment,
      order_id: orderId,
      status: action === 'success' ? 'PAID_SIMULATED' as const : 'PAYMENT_FAILED' as const,
      decided_at: '2026-01-01T00:01:00+00:00',
      simulation_action_token: null,
    })),
  }
}

describe('Customer order flow', () => {
  beforeEach(() => {
    let sequence = 0
    vi.stubGlobal('crypto', {
      randomUUID: () => `00000000-0000-4000-8000-${String(++sequence).padStart(12, '0')}`,
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('sends Hindi, Hinglish, and English messages to the persistent draft service', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    render(<CustomerChatPage api={api} />)

    const composer = screen.getByRole('textbox', { name: 'Your order' })
    const messages = [
      '2 kg chawal aur 1 Maggi',
      'मुझे दो चाय और 3 कॉफी चाहिए',
      'Bhai 2 Maggi aur 1 tea de do',
    ]

    for (const message of messages) {
      await user.clear(composer)
      await user.type(composer, message)
      await user.click(screen.getByRole('button', { name: 'Send order' }))
      await waitFor(() => {
        expect(api.createOrderDraft).toHaveBeenLastCalledWith(message, expect.any(String))
      })
    }

    expect(api.createOrderDraft).toHaveBeenCalledTimes(3)
    expect(api.parseCustomerOrder).not.toHaveBeenCalled()
  })

  it('shows only server-priced snapshots and the server total before confirmation', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    render(<CustomerChatPage api={api} />)

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal aur 1 Maggi')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    const summary = await screen.findByRole('region', { name: 'Order draft summary' })
    expect(within(summary).getByText('chawal')).toBeInTheDocument()
    expect(within(summary).getByText('2 kg')).toBeInTheDocument()
    expect(within(summary).getAllByText(/Catalogue price:.*₹1\.23/)).toHaveLength(2)
    expect(within(summary).getByText('₹3.69')).toBeInTheDocument()
    expect(within(summary).getByText(/confirmation reserves stock/i)).toBeInTheDocument()
    expect(within(summary).getByText(/does not deduct inventory/i)).toBeInTheDocument()
    expect(within(summary).getByRole('button', { name: 'Confirm order' })).toBeDisabled()
  })

  it('shows clarification for an unknown catalogue product without a draft', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => clarificationOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })

    await user.type(composer, '2 unknown tea')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    expect(await screen.findByText(/was not found in the catalogue/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Order draft summary' })).not.toBeInTheDocument()
    expect(composer).toHaveValue('2 unknown tea')
  })

  it('rejects blank and overlong messages before contacting MCP', async () => {
    const api = createApi(async () => draftOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })
    const form = composer.closest('form')
    if (!form) throw new Error('The chat composer form was not rendered')

    fireEvent.submit(form)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Enter an order between 3 and 4,000 characters.',
    )
    expect(api.createOrderDraft).not.toHaveBeenCalled()

    fireEvent.change(composer, { target: { value: 'x'.repeat(4001) } })
    fireEvent.submit(form)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Enter an order between 3 and 4,000 characters.',
    )
    expect(api.createOrderDraft).not.toHaveBeenCalled()
  })

  it('retries an uncertain draft request with the same idempotency key', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    api.createOrderDraft
      .mockRejectedValueOnce(new InventoryApiError('timeout', 'timeout'))
      .mockResolvedValueOnce(draftOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })
    const orderText = '2 kg chawal'

    await user.type(composer, orderText)
    await user.click(screen.getByRole('button', { name: 'Send order' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The local order service took too long to respond.',
    )
    expect(composer).toHaveValue(orderText)

    await user.click(screen.getByRole('button', { name: 'Retry order request' }))
    expect(await screen.findByRole('region', { name: 'Order draft summary' })).toBeInTheDocument()
    expect(api.createOrderDraft.mock.calls[0][1]).toBe(api.createOrderDraft.mock.calls[1][1])
  })

  it('keeps sending disabled and prevents duplicate draft requests while pending', async () => {
    const user = userEvent.setup()
    let resolveDraft!: (output: OrderDraftResult) => void
    const api = createApi(() => new Promise((resolve) => {
      resolveDraft = resolve
    }))
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })
    await user.type(composer, '2 kg chawal')
    const submit = screen.getByRole('button', { name: 'Send order' })
    await user.click(submit)

    expect(submit).toBeDisabled()
    expect(composer).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent('creating a priced draft')

    const form = composer.closest('form')
    if (!form) throw new Error('The chat composer form was not rendered')
    fireEvent.submit(form)
    expect(api.createOrderDraft).toHaveBeenCalledTimes(1)

    resolveDraft(draftOutput)
    expect(await screen.findByRole('region', { name: 'Order draft summary' })).toBeInTheDocument()
  })

  it('requires explicit customer approval and confirms through the backend', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    const simulatedPayments = createPaymentApi()
    render(<CustomerChatPage api={api} paymentApi={simulatedPayments} />)
    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    const checkbox = await screen.findByRole('checkbox', {
      name: 'I approve these items and this total',
    })
    const confirmButton = screen.getByRole('button', { name: 'Confirm order' })
    expect(confirmButton).toBeDisabled()
    expect(api.confirmOrder).not.toHaveBeenCalled()

    await user.click(checkbox)
    await user.click(confirmButton)
    expect(await screen.findByText('SIMULATED PAYMENT — NO REAL MONEY TRANSFERRED'))
      .toBeInTheDocument()
    expect(screen.getByText('₹3.69')).toBeInTheDocument()
    expect(api.confirmOrder).toHaveBeenCalledWith(7, expect.any(String))
    expect(simulatedPayments.createSimulatedPayment).toHaveBeenCalledWith(7, expect.any(String))
  })

  it('shows confirmation failures beside the order and retries with the same key', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    api.confirmOrder
      .mockRejectedValueOnce(new InventoryApiError('server', 'server'))
      .mockResolvedValueOnce({ order: confirmedOrder, replayed: true })
    render(<CustomerChatPage api={api} paymentApi={createPaymentApi()} />)
    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal')
    await user.click(screen.getByRole('button', { name: 'Send order' }))
    await user.click(await screen.findByRole('checkbox', {
      name: 'I approve these items and this total',
    }))
    await user.click(screen.getByRole('button', { name: 'Confirm order' }))

    const summary = screen.getByRole('region', { name: 'Order draft summary' })
    expect(await within(summary).findByRole('alert')).toHaveTextContent(
      'The local order service could not complete this request.',
    )
    await user.click(within(summary).getByRole('button', { name: 'Confirm order' }))
    expect(await screen.findByText('SIMULATED PAYMENT — NO REAL MONEY TRANSFERRED'))
      .toBeInTheDocument()
    expect(api.confirmOrder.mock.calls[0][1]).toBe(api.confirmOrder.mock.calls[1][1])
  })

  it('does not offer reservation cancellation while payment is pending', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    const simulatedPayments = createPaymentApi()
    render(<CustomerChatPage api={api} paymentApi={simulatedPayments} />)
    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal')
    await user.click(screen.getByRole('button', { name: 'Send order' }))
    await user.click(await screen.findByRole('checkbox', {
      name: 'I approve these items and this total',
    }))
    await user.click(screen.getByRole('button', { name: 'Confirm order' }))
    await screen.findByText('SIMULATED PAYMENT — NO REAL MONEY TRANSFERRED')
    await user.click(screen.getByRole('button', { name: 'Return to order' }))

    expect(screen.getByRole('button', { name: 'Continue payment simulation' }))
      .toBeInTheDocument()
    expect(screen.queryByRole('checkbox', {
      name: 'Cancel this order and release its reservation',
    })).not.toBeInTheDocument()
    expect(api.releaseOrderReservation).not.toHaveBeenCalled()
  })

  it('renders customer input as text, not executable markup', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    render(<CustomerChatPage api={api} />)
    const unsafeText = '<img src=x onerror=alert(1)>'

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), unsafeText)
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    expect(await screen.findByText(unsafeText)).toBeInTheDocument()
    expect(document.querySelector('img')).not.toBeInTheDocument()
  })

  it('sends with Enter and keeps Shift+Enter available for multiline messages', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => draftOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })

    await user.type(composer, '2 tea')
    await user.keyboard('{Shift>}{Enter}{/Shift}')
    expect(composer).toHaveValue('2 tea\n')
    expect(api.createOrderDraft).not.toHaveBeenCalled()

    await user.type(composer, 'and 1 coffee')
    await user.keyboard('{Enter}')
    await waitFor(() => expect(api.createOrderDraft).toHaveBeenCalledOnce())
    expect(api.createOrderDraft).toHaveBeenCalledWith('2 tea\nand 1 coffee', expect.any(String))
  })

  it('shows malformed backend data as an error instead of a success bubble', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => {
      throw new OrderResponseValidationError()
    })
    render(<CustomerChatPage api={api} />)

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The order service response could not be verified.',
    )
    expect(screen.queryByRole('region', { name: 'Order draft summary' })).not.toBeInTheDocument()
  })
})
