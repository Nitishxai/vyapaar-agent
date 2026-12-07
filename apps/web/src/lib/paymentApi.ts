import type {
  InvoiceMetadata,
  PaymentSimulationApi,
  SimulatedPaymentAction,
  SimulatedPaymentSession,
} from '../types/payments'
import {
  PaymentApiError,
  PaymentResponseValidationError,
  validateInvoiceMetadata,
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

  constructor(fetchImpl: typeof fetch = (...args) => globalThis.fetch(...args)) {
    this.fetchImpl = fetchImpl === globalThis.fetch
      ? (...args) => globalThis.fetch(...args)
      : fetchImpl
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

  async issueOrGetInvoice(
    orderId: number,
    paymentId: number,
    simulatedReference: string,
    paymentIdempotencyKey: string,
  ): Promise<InvoiceMetadata> {
    let response: Response
    try {
      response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })(`/api/orders/${orderId}/invoice`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({
          payment_id: paymentId,
          simulated_reference: simulatedReference,
          payment_idempotency_key: paymentIdempotencyKey,
        }),
      })
    } catch {
      throw new PaymentApiError(
        'INVOICE_SERVICE_UNAVAILABLE',
        'Could not reach the local invoice service. Retry when it is available.',
      )
    }

    let body: unknown
    try {
      body = await response.json() as unknown
    } catch {
      throw new PaymentApiError(
        'INVOICE_INVALID_RESPONSE',
        'The local invoice service returned an unreadable response.',
      )
    }

    if (!response.ok) throw errorFromResponse(body)

    try {
      return validateInvoiceMetadata(body)
    } catch (error) {
      if (error instanceof PaymentResponseValidationError) {
        throw new PaymentApiError(
          'INVOICE_INVALID_RESPONSE',
          'The invoice metadata could not be verified.',
        )
      }
      throw error
    }
  }

  async downloadInvoicePdf(
    orderId: number,
    accessToken: string,
  ): Promise<{ blob: Blob; filename: string }> {
    let response: Response
    try {
      response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })(`/api/orders/${orderId}/invoice/download`, {
        method: 'GET',
        headers: { Authorization: `Bearer ${accessToken}` },
        credentials: 'same-origin',
        cache: 'no-store',
      })
    } catch {
      throw new PaymentApiError(
        'INVOICE_SERVICE_UNAVAILABLE',
        'Could not reach the local invoice service to download the PDF.',
      )
    }

    if (!response.ok) {
      let body: unknown = null
      try {
        body = await response.json() as unknown
      } catch {
        // Fallback to generic error below
      }
      throw errorFromResponse(body)
    }

    const contentType = response.headers.get('Content-Type') ?? ''
    if (!contentType.toLowerCase().includes('application/pdf')) {
      throw new PaymentApiError(
        'INVOICE_INVALID_RESPONSE',
        'The invoice endpoint did not return a PDF document.',
      )
    }

    const disposition = response.headers.get('Content-Disposition') ?? ''
    const match = /filename="([A-Za-z0-9_-]+\.pdf)"/.exec(disposition)
    const filename = match?.[1] ?? `invoice-order-${orderId}.pdf`
    const blob = await response.blob()
    return { blob, filename }
  }

  private async request(
    path: string,
    init: RequestInit,
  ): Promise<SimulatedPaymentSession> {
    let response: Response
    try {
      response = await ((...args: Parameters<typeof fetch>) => { const fn = this.fetchImpl; return fn(...args) })(path, { ...init, credentials: 'same-origin' })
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
