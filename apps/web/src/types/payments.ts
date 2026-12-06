export type SimulatedPaymentStatus =
  | 'PENDING'
  | 'PAID_SIMULATED'
  | 'PAYMENT_FAILED'
  | 'EXPIRED'

export type SimulatedPaymentAction = 'success' | 'failure'

export interface SimulatedPaymentSession {
  id: number
  order_id: number
  amount_paise: number
  status: SimulatedPaymentStatus
  simulated_reference: string
  created_at: string
  expires_at: string
  decided_at: string | null
  demo_mode_active: boolean
  simulation_action_token: string | null
}

export interface PaymentSimulationApi {
  createSimulatedPayment(
    orderId: number,
    idempotencyKey: string,
  ): Promise<SimulatedPaymentSession>
  getSimulatedPayment(paymentId: number): Promise<SimulatedPaymentSession>
  completeSimulatedPayment(
    paymentId: number,
    orderId: number,
    action: SimulatedPaymentAction,
    simulationActionToken: string,
  ): Promise<SimulatedPaymentSession>
  issueOrGetInvoice?(
    orderId: number,
    paymentId: number,
    simulatedReference: string,
    paymentIdempotencyKey: string,
  ): Promise<InvoiceMetadata>
  downloadInvoicePdf?(
    orderId: number,
    accessToken: string,
  ): Promise<{ blob: Blob; filename: string }>
}

export class PaymentApiError extends Error {
  readonly code: string

  constructor(code: string, message: string) {
    super(message)
    this.code = code
    this.name = 'PaymentApiError'
  }
}

export class PaymentResponseValidationError extends Error {
  constructor() {
    super('The payment service returned a response that could not be verified.')
    this.name = 'PaymentResponseValidationError'
  }
}

const PAYMENT_STATUSES: SimulatedPaymentStatus[] = [
  'PENDING',
  'PAID_SIMULATED',
  'PAYMENT_FAILED',
  'EXPIRED',
]
const PAYMENT_SESSION_KEYS = [
  'id',
  'order_id',
  'amount_paise',
  'status',
  'simulated_reference',
  'created_at',
  'expires_at',
  'decided_at',
  'demo_mode_active',
  'simulation_action_token',
]

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasExactKeys(value: Record<string, unknown>, expected: string[]): boolean {
  const keys = Object.keys(value)
  return keys.length === expected.length
    && expected.every((key) => Object.prototype.hasOwnProperty.call(value, key))
}

function isPositiveSafeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

function isNonNegativeSafeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function isDateTime(value: unknown): value is string {
  return typeof value === 'string' && Number.isFinite(Date.parse(value))
}

export function validateSimulatedPaymentSession(
  value: unknown,
): SimulatedPaymentSession {
  if (
    !isRecord(value)
    || !hasExactKeys(value, PAYMENT_SESSION_KEYS)
    || !isPositiveSafeInteger(value.id)
    || !isPositiveSafeInteger(value.order_id)
    || !isNonNegativeSafeInteger(value.amount_paise)
    || typeof value.status !== 'string'
    || !PAYMENT_STATUSES.includes(value.status as SimulatedPaymentStatus)
    || typeof value.simulated_reference !== 'string'
    || !/^SIM-[A-F0-9]{32}$/.test(value.simulated_reference)
    || !isDateTime(value.created_at)
    || !isDateTime(value.expires_at)
    || (value.decided_at !== null && !isDateTime(value.decided_at))
    || typeof value.demo_mode_active !== 'boolean'
    || (
      value.simulation_action_token !== null
      && (
        typeof value.simulation_action_token !== 'string'
        || !/^[A-Za-z0-9_-]{32,128}$/.test(value.simulation_action_token)
      )
    )
    || (value.status === 'PENDING' && value.decided_at !== null)
    || (value.status !== 'PENDING' && value.decided_at === null)
    || (value.status !== 'PENDING' && value.simulation_action_token !== null)
  ) {
    throw new PaymentResponseValidationError()
  }

  return {
    id: value.id,
    order_id: value.order_id,
    amount_paise: value.amount_paise,
    status: value.status as SimulatedPaymentStatus,
    simulated_reference: value.simulated_reference,
    created_at: value.created_at,
    expires_at: value.expires_at,
    decided_at: value.decided_at,
    demo_mode_active: value.demo_mode_active,
    simulation_action_token: value.simulation_action_token,
  }
}
export interface InvoiceMetadata {
  invoice_id: number
  invoice_number: string
  order_id: number
  payment_id: number
  subtotal_paise: number
  tax_paise: number
  total_paise: number
  shop_name: string
  customer_name: string
  payment_status: 'PAID_SIMULATED'
  payment_reference: string
  created_at: string
  invoice_access_token: string | null
  token_expires_at: string | null
}

const INVOICE_METADATA_KEYS = [
  'invoice_id',
  'invoice_number',
  'order_id',
  'payment_id',
  'subtotal_paise',
  'tax_paise',
  'total_paise',
  'shop_name',
  'customer_name',
  'payment_status',
  'payment_reference',
  'created_at',
  'invoice_access_token',
  'token_expires_at',
]

export function validateInvoiceMetadata(value: unknown): InvoiceMetadata {
  if (
    !isRecord(value)
    || !hasExactKeys(value, INVOICE_METADATA_KEYS)
    || !isPositiveSafeInteger(value.invoice_id)
    || typeof value.invoice_number !== 'string'
    || !/^INV-[0-9]{4}-[0-9]{6,}$/.test(value.invoice_number)
    || !isPositiveSafeInteger(value.order_id)
    || !isPositiveSafeInteger(value.payment_id)
    || !isNonNegativeSafeInteger(value.subtotal_paise)
    || !isNonNegativeSafeInteger(value.tax_paise)
    || !isNonNegativeSafeInteger(value.total_paise)
    || value.total_paise !== value.subtotal_paise + value.tax_paise
    || typeof value.shop_name !== 'string'
    || typeof value.customer_name !== 'string'
    || value.payment_status !== 'PAID_SIMULATED'
    || typeof value.payment_reference !== 'string'
    || !isDateTime(value.created_at)
    || (
      value.invoice_access_token !== null
      && (typeof value.invoice_access_token !== 'string' || value.invoice_access_token.length < 16)
    )
  ) {
    throw new PaymentResponseValidationError()
  }

  return {
    invoice_id: value.invoice_id,
    invoice_number: value.invoice_number,
    order_id: value.order_id,
    payment_id: value.payment_id,
    subtotal_paise: value.subtotal_paise,
    tax_paise: value.tax_paise,
    total_paise: value.total_paise,
    shop_name: value.shop_name,
    customer_name: value.customer_name,
    payment_status: 'PAID_SIMULATED',
    payment_reference: value.payment_reference,
    created_at: value.created_at,
    invoice_access_token: value.invoice_access_token,
    token_expires_at: typeof value.token_expires_at === 'string' ? value.token_expires_at : null,
  }
}
