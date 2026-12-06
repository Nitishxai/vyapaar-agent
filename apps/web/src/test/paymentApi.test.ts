import { describe, expect, it, vi } from 'vitest'
import { HttpPaymentApi } from '../lib/paymentApi'

const paymentResponse = {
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

function response(body: unknown, ok = true): Response {
  return {
    ok,
    json: async () => body,
  } as Response
}

describe('Payment REST client', () => {
  it('creates a payment session without accepting a client amount', async () => {
    const fetchImpl = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => (
      response(paymentResponse)
    ))
    const api = new HttpPaymentApi(fetchImpl)

    const result = await api.createSimulatedPayment(
      7,
      '00000000-0000-4000-8000-000000000001',
    )

    expect(result.amount_paise).toBe(369)
    expect(fetchImpl).toHaveBeenCalledWith(
      '/api/payments/simulated',
      expect.objectContaining({
        method: 'POST',
        credentials: 'same-origin',
        body: JSON.stringify({
          order_id: 7,
          idempotency_key: '00000000-0000-4000-8000-000000000001',
        }),
      }),
    )
    expect(JSON.parse(fetchImpl.mock.calls[0][1]?.body as string)).not.toHaveProperty(
      'amount_paise',
    )
  })

  it('sends the order association, explicit action, and action token', async () => {
    const fetchImpl = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => response({
      ...paymentResponse,
      status: 'PAID_SIMULATED',
      decided_at: '2026-01-01T00:01:00+00:00',
      simulation_action_token: null,
    }))
    const api = new HttpPaymentApi(fetchImpl)

    await api.completeSimulatedPayment(11, 7, 'success', 'a'.repeat(43))

    expect(fetchImpl).toHaveBeenCalledWith(
      '/api/payments/simulated/11/complete',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          order_id: 7,
          action: 'success',
          simulation_action_token: 'a'.repeat(43),
        }),
      }),
    )
  })

  it('surfaces stable safe API error codes', async () => {
    const fetchImpl = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => response({
      error: {
        code: 'DEMO_MODE_DISABLED',
        message: 'Payment simulation actions are disabled.',
        request_id: 'req-test',
      },
    }, false))
    const api = new HttpPaymentApi(fetchImpl)

    await expect(api.getSimulatedPayment(11)).rejects.toMatchObject({
      code: 'DEMO_MODE_DISABLED',
      message: 'Payment simulation actions are disabled.',
    })
  })
})
