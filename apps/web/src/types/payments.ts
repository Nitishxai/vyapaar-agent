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
