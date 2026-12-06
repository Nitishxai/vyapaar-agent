import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import {
  SimulatedPaymentPage,
} from '../pages/SimulatedPaymentPage'
import type {
  PaymentSimulationApi,
  SimulatedPaymentSession,
} from '../types/payments'
import type { PersistedOrder } from '../types/orders'

const order: PersistedOrder = {
  order_id: 7,
  status: 'confirmed',
  total_paise: 369,
  items: [{
    product_id: 3,
    product_name: 'Tea',
    unit: 'pack',
    quantity: 3,
    unit_price_paise: 123,
    line_total_paise: 369,
  }],
  created_at: '2026-01-01T00:00:00+00:00',
  updated_at: '2026-01-01T00:00:00+00:00',
}

function paymentSession(
  status: SimulatedPaymentSession['status'] = 'PENDING',
  demoMode = true,
): SimulatedPaymentSession {
  return {
    id: 11,
    order_id: order.order_id,
    amount_paise: order.total_paise,
    status,
    simulated_reference: 'SIM-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA',
    created_at: '2026-01-01T00:00:00+00:00',
    expires_at: '2030-01-01T00:00:00+00:00',
    decided_at: status === 'PENDING' ? null : '2026-01-01T00:01:00+00:00',
    demo_mode_active: demoMode,
    simulation_action_token: status === 'PENDING' && demoMode ? 'a'.repeat(43) : null,
  }
}

function createApi(
  overrides: Partial<PaymentSimulationApi> = {},
): PaymentSimulationApi {
  return {
    createSimulatedPayment: vi.fn(async () => paymentSession()),
    getSimulatedPayment: vi.fn(async () => paymentSession()),
    completeSimulatedPayment: vi.fn(async (_id, _orderId, action) => (
      paymentSession(action === 'success' ? 'PAID_SIMULATED' : 'PAYMENT_FAILED')
    )),
    ...overrides,
  }
}

function renderPaymentPage(
  api: PaymentSimulationApi,
  initialSession: SimulatedPaymentSession | null = null,
) {
  return render(
    <SimulatedPaymentPage
      api={api}
      initialIdempotencyKey={undefined}
      initialSession={initialSession}
      onBack={vi.fn()}
      onIdempotencyKeyChange={vi.fn()}
      onPaymentChange={vi.fn()}
      order={order}
    />,
  )
}

describe('Simulated payment screen', () => {
  it('creates a session and prominently identifies it as simulation-only', async () => {
    const api = createApi()
    renderPaymentPage(api)

    expect(await screen.findByText('SIMULATED PAYMENT — NO REAL MONEY TRANSFERRED'))
      .toBeInTheDocument()
    expect(await screen.findByText('Awaiting simulation')).toBeInTheDocument()
    expect(screen.getByText('₹3.69')).toBeInTheDocument()
    expect(screen.getByText('#7')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Simulate success' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Simulate failure' })).toBeEnabled()
    expect(api.createSimulatedPayment).toHaveBeenCalledWith(7, expect.any(String))
  })

  it('records success as simulated and leaves stock finalization to a later function', async () => {
    const user = userEvent.setup()
    const api = createApi()
    renderPaymentPage(api)
    await screen.findByText('Awaiting simulation')

    await user.click(screen.getByRole('button', { name: 'Simulate success' }))

    expect(await screen.findByText('Success simulated')).toBeInTheDocument()
    expect(screen.getByText(/stock remains reserved; no inventory is deducted in this function/i))
      .toBeInTheDocument()
    expect(api.completeSimulatedPayment).toHaveBeenCalledWith(
      11,
      7,
      'success',
      'a'.repeat(43),
    )
    expect(screen.queryByRole('button', { name: 'Simulate failure' })).not.toBeInTheDocument()
  })

  it('shows failure without suggesting stock was deducted', async () => {
    const user = userEvent.setup()
    const api = createApi()
    renderPaymentPage(api)
    await screen.findByText('Awaiting simulation')

    await user.click(screen.getByRole('button', { name: 'Simulate failure' }))

    expect(await screen.findByText('Failure simulated')).toBeInTheDocument()
    expect(screen.getByText(/No stock was deducted/)).toBeInTheDocument()
  })

  it('shows expired state and disables simulation controls', async () => {
    const expired = paymentSession('EXPIRED')
    const api = createApi({
      getSimulatedPayment: vi.fn(async () => expired),
    })
    renderPaymentPage(api, expired)

    expect(await screen.findByText('Session expired')).toBeInTheDocument()
    expect(screen.getByText(/No stock was deducted/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Simulate success' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Simulate failure' })).not.toBeInTheDocument()
  })

  it('does not expose success or failure actions outside demo mode', async () => {
    const inactive = paymentSession('PENDING', false)
    const api = createApi({
      createSimulatedPayment: vi.fn(async () => inactive),
    })
    renderPaymentPage(api)

    expect(await screen.findByText('Demo mode is inactive. Payment simulation actions are disabled.'))
      .toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Simulate success' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Simulate failure' })).not.toBeInTheDocument()
  })

  it('offers an explicit retry when session creation fails', async () => {
    const user = userEvent.setup()
    const create = vi.fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(paymentSession())
    const api = createApi({ createSimulatedPayment: create })
    renderPaymentPage(api)

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The payment request could not be completed.',
    )
    await user.click(screen.getByRole('button', { name: 'Retry session creation' }))
    expect(await screen.findByText('Awaiting simulation')).toBeInTheDocument()
    expect(create).toHaveBeenCalledTimes(2)
    expect(create.mock.calls[0][1]).toBe(create.mock.calls[1][1])
  })

  it('rejects a response associated with a different order or amount', async () => {
    const api = createApi({
      createSimulatedPayment: vi.fn(async () => ({
        ...paymentSession(),
        amount_paise: 1,
      })),
    })
    renderPaymentPage(api)

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The payment request could not be completed.',
    )
    expect(screen.queryByRole('button', { name: 'Simulate success' })).not.toBeInTheDocument()
  })
})
