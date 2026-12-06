import type {
  PaymentSimulationApi,
  SimulatedPaymentAction,
  SimulatedPaymentSession,
} from '../types/payments'
import {
  PaymentApiError,
  PaymentResponseValidationError,
  validateSimulatedPaymentSession,
} from '../types/payments'

function errorFromResponse(value: unknown): PaymentApiError {
  if (
    typeof value === 'object'
    && value !== null
    && 'error' in value
    && typeof value.error === 'object'
    && value.error !== null
  ) {
    const error = value.error
    if (
      'code' in error
      && typeof error.code === 'string'
      && /^[A-Z][A-Z0-9_]{1,63}$/.test(error.code)
      && 'message' in error
      && typeof error.message === 'string'
      && error.message.trim().length > 0
      && error.message.length <= 300
    ) {
      return new PaymentApiError(error.code, error.message)
    }
  }
  return new PaymentApiError(
    'PAYMENT_SERVICE_ERROR',
    'The local payment service could not complete this request.',
  )
}

export class HttpPaymentApi implements PaymentSimulationApi {
  private readonly fetchImpl: typeof fetch

  constructor(fetchImpl: typeof fetch = globalThis.fetch) {
    this.fetchImpl = fetchImpl
  }

  async createSimulatedPayment(
    orderId: number,
    idempotencyKey: string,
  ): Promise<SimulatedPaymentSession> {
    return this.request('/api/payments/simulated', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ order_id: orderId, idempotency_key: idempotencyKey }),
    })
  }

  async getSimulatedPayment(paymentId: number): Promise<SimulatedPaymentSession> {
    return this.request(`/api/payments/simulated/${paymentId}`, {
      method: 'GET',
      cache: 'no-store',
    })
  }

  async completeSimulatedPayment(
    paymentId: number,
    orderId: number,
    action: SimulatedPaymentAction,
    simulationActionToken: string,
  ): Promise<SimulatedPaymentSession> {
    return this.request(`/api/payments/simulated/${paymentId}/complete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        order_id: orderId,
        action,
        simulation_action_token: simulationActionToken,
      }),
    })
  }

  private async request(
    path: string,
    init: RequestInit,
  ): Promise<SimulatedPaymentSession> {
    let response: Response
    try {
      response = await this.fetchImpl(path, { ...init, credentials: 'same-origin' })
    } catch {
      throw new PaymentApiError(
        'PAYMENT_SERVICE_UNAVAILABLE',
        'Could not reach the local payment service. Your order remains unchanged; retry when it is available.',
      )
    }

    let body: unknown
    try {
      body = await response.json() as unknown
    } catch {
      throw new PaymentApiError(
        'PAYMENT_INVALID_RESPONSE',
        'The local payment service returned an unreadable response. Refresh the payment status before retrying.',
      )
    }

    if (!response.ok) throw errorFromResponse(body)

    try {
      return validateSimulatedPaymentSession(body)
    } catch (error) {
      if (error instanceof PaymentResponseValidationError) {
        throw new PaymentApiError(
          'PAYMENT_INVALID_RESPONSE',
          'The payment response could not be verified. Refresh the payment status before retrying.',
        )
      }
      throw error
    }
  }
}

export const paymentApi = new HttpPaymentApi()
