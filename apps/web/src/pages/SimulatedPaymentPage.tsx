import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  CircleAlert,
  CircleCheck,
  Clock3,
  LoaderCircle,
  RefreshCw,
  XCircle,
} from 'lucide-react'
import type {
  PaymentSimulationApi,
  SimulatedPaymentAction,
  SimulatedPaymentSession,
} from '../types/payments'
import {
  PaymentApiError,
  PaymentResponseValidationError,
} from '../types/payments'
import type { PersistedOrder } from '../types/orders'
import './SimulatedPaymentPage.css'

interface SimulatedPaymentPageProps {
  order: PersistedOrder
  api: PaymentSimulationApi
  initialSession: SimulatedPaymentSession | null
  initialIdempotencyKey: string | undefined
  onBack: () => void
  onPaymentChange: (session: SimulatedPaymentSession) => void
  onIdempotencyKeyChange: (key: string) => void
}

function formatRupees(paise: number): string {
  const rupees = Math.floor(paise / 100).toLocaleString('en-IN')
  const cents = String(paise % 100).padStart(2, '0')
  return `₹${rupees}.${cents}`
}

function makeIdempotencyKey(): string {
  if (!globalThis.crypto?.randomUUID) {
    throw new Error('Secure payment request IDs are unavailable in this browser.')
  }
  return globalThis.crypto.randomUUID()
}

function messageForPaymentError(error: unknown): string {
  if (error instanceof PaymentApiError) return error.message
  return 'The payment request could not be completed. Refresh the status or retry.'
}

function statusLabel(status: SimulatedPaymentSession['status']): string {
  switch (status) {
    case 'PENDING':
      return 'Awaiting simulation'
    case 'PAID_SIMULATED':
      return 'Success simulated'
    case 'PAYMENT_FAILED':
      return 'Failure simulated'
    case 'EXPIRED':
      return 'Session expired'
  }
}

export function SimulatedPaymentPage({
  order,
  api,
  initialSession,
  initialIdempotencyKey,
  onBack,
  onPaymentChange,
  onIdempotencyKeyChange,
}: SimulatedPaymentPageProps) {
  const [session, setSession] = useState(initialSession)
  const [pendingAction, setPendingAction] = useState<'create' | SimulatedPaymentAction | 'refresh' | null>(
    null,
  )
  const [error, setError] = useState<string | null>(null)
  const idempotencyKey = useRef(initialIdempotencyKey ?? null)
  const activeRequest = useRef(false)
  const createRequest = useRef<Promise<SimulatedPaymentSession> | null>(null)

  const verifyOrderAssociation = useCallback((payment: SimulatedPaymentSession) => {
    if (
      payment.order_id !== order.order_id
      || payment.amount_paise !== order.total_paise
    ) {
      throw new PaymentResponseValidationError()
    }
    return payment
  }, [order.order_id, order.total_paise])

  const createSession = useCallback(async (
    isCurrent: () => boolean = () => true,
    showLoading: boolean = true,
  ) => {
    activeRequest.current = true
    if (showLoading) {
      setPendingAction('create')
      setError(null)
    }
    let request: Promise<SimulatedPaymentSession> | null = null
    try {
      if (!idempotencyKey.current) {
        idempotencyKey.current = makeIdempotencyKey()
        onIdempotencyKeyChange(idempotencyKey.current)
      }
      request = createRequest.current ?? api.createSimulatedPayment(
          order.order_id,
          idempotencyKey.current,
        )
      createRequest.current = request
      const created = verifyOrderAssociation(await request)
      if (!isCurrent()) return
      setSession(created)
      onPaymentChange(created)
    } catch (cause) {
      if (isCurrent()) setError(messageForPaymentError(cause))
    } finally {
      if (request && createRequest.current === request) createRequest.current = null
      activeRequest.current = false
      if (isCurrent() && showLoading) setPendingAction(null)
    }
  }, [
    api,
    order.order_id,
    onIdempotencyKeyChange,
    onPaymentChange,
    verifyOrderAssociation,
  ])

  useEffect(() => {
    let currentEffect = true
    const timeoutId = globalThis.setTimeout(() => {
      if (initialSession) {
        void api.getSimulatedPayment(initialSession.id)
          .then((latest) => {
            if (!currentEffect) return
            const current = verifyOrderAssociation({
              ...latest,
              simulation_action_token: latest.status === 'PENDING'
                ? initialSession.simulation_action_token
                : null,
            })
            setSession(current)
            onPaymentChange(current)
            setError(null)
          })
          .catch((cause: unknown) => {
            if (currentEffect) setError(messageForPaymentError(cause))
          })
      } else {
        void createSession(() => currentEffect, false)
      }
    }, 0)
    return () => {
      currentEffect = false
      globalThis.clearTimeout(timeoutId)
    }
  }, [
    api,
    createSession,
    initialSession,
    onPaymentChange,
    verifyOrderAssociation,
  ])

  async function completePayment(action: SimulatedPaymentAction) {
    if (
      !session
      || !session.demo_mode_active
      || !session.simulation_action_token
      || activeRequest.current
    ) {
      return
    }

    activeRequest.current = true
    setPendingAction(action)
    setError(null)
    try {
      const completed = verifyOrderAssociation(await api.completeSimulatedPayment(
        session.id,
        order.order_id,
        action,
        session.simulation_action_token,
      ))
      setSession(completed)
      onPaymentChange(completed)
    } catch (cause) {
      try {
        const latest = verifyOrderAssociation(await api.getSimulatedPayment(session.id))
        const refreshed = {
          ...latest,
          simulation_action_token: latest.status === 'PENDING'
            ? session.simulation_action_token
            : null,
        }
        setSession(refreshed)
        onPaymentChange(refreshed)
        if (latest.status === 'PENDING') setError(messageForPaymentError(cause))
      } catch {
        setError(messageForPaymentError(cause))
      }
    } finally {
      activeRequest.current = false
      setPendingAction(null)
    }
  }

  const isPending = pendingAction !== null
  const isTerminal = session !== null && session.status !== 'PENDING'
  const canSimulate = Boolean(
    session?.status === 'PENDING'
    && session.demo_mode_active
    && session.simulation_action_token,
  )

  return (
    <section className="simulated-payment" aria-labelledby="simulated-payment-title">
      <button className="simulated-payment-back" onClick={onBack} type="button">
        <ArrowLeft size={17} aria-hidden="true" />
        Return to order
      </button>

      <div className="simulated-payment-notice" role="note">
        <strong>SIMULATED PAYMENT — NO REAL MONEY TRANSFERRED</strong>
        <span>This local demo records a test outcome only. It is not a UPI payment.</span>
      </div>

      <header className="simulated-payment-heading">
        <h1 id="simulated-payment-title">Payment simulation</h1>
        <p>Review the confirmed order and choose a demo outcome.</p>
      </header>

      <div className="simulated-payment-panel" aria-busy={isPending}>
        <div className="simulated-payment-order">
          <div>
            <span className="simulated-payment-label">Order reference</span>
            <strong>#{order.order_id}</strong>
          </div>
          <div className="simulated-payment-amount">
            <span className="simulated-payment-label">Authoritative order amount</span>
            <strong>{formatRupees(session?.amount_paise ?? order.total_paise)}</strong>
          </div>
        </div>

        <div className={`simulated-payment-status simulated-payment-status--${session?.status ?? 'PENDING'}`}>
          {session?.status === 'PAID_SIMULATED' ? (
            <CircleCheck size={19} aria-hidden="true" />
          ) : session?.status === 'PAYMENT_FAILED' ? (
            <XCircle size={19} aria-hidden="true" />
          ) : session?.status === 'EXPIRED' ? (
            <Clock3 size={19} aria-hidden="true" />
          ) : (
            <Clock3 size={19} aria-hidden="true" />
          )}
          <span role="status">{session ? statusLabel(session.status) : 'Creating simulation session'}</span>
        </div>

        {session && (
          <dl className="simulated-payment-details">
            <div>
              <dt>Simulation reference</dt>
              <dd>{session.simulated_reference}</dd>
            </div>
            {session.status === 'PENDING' && (
              <div>
                <dt>Session expires</dt>
                <dd>{new Date(session.expires_at).toLocaleString()}</dd>
              </div>
            )}
          </dl>
        )}

        {isPending && (
          <p className="simulated-payment-loading" role="status">
            <LoaderCircle className="simulated-payment-spinner" size={17} aria-hidden="true" />
            {pendingAction === 'create'
              ? 'Creating a local payment simulation...'
              : pendingAction === 'refresh'
                ? 'Checking the latest payment status...'
                : pendingAction === 'success'
                  ? 'Recording simulated success...'
                  : 'Recording simulated failure...'}
          </p>
        )}

        {error && (
          <div className="simulated-payment-error" role="alert">
            <CircleAlert size={18} aria-hidden="true" />
            <p>{error}</p>
          </div>
        )}

        {!session && !isPending && (
          <button
            className="simulated-payment-primary"
            onClick={() => void createSession()}
            type="button"
          >
            <RefreshCw size={17} aria-hidden="true" />
            Retry session creation
          </button>
        )}

        {session?.status === 'PENDING' && !session.demo_mode_active && (
          <p className="simulated-payment-unavailable" role="status">
            Demo mode is inactive. Payment simulation actions are disabled.
          </p>
        )}

        {canSimulate && (
          <div className="simulated-payment-actions">
            <button
              className="simulated-payment-primary"
              disabled={isPending}
              onClick={() => void completePayment('success')}
              type="button"
            >
              Simulate success
            </button>
            <button
              className="simulated-payment-secondary"
              disabled={isPending}
              onClick={() => void completePayment('failure')}
              type="button"
            >
              Simulate failure
            </button>
          </div>
        )}

        {isTerminal && (
          <p className="simulated-payment-result" role="status">
            {session.status === 'PAID_SIMULATED'
              ? 'Success is recorded as a simulation only. Stock remains reserved; no inventory is deducted in this function.'
              : session.status === 'PAYMENT_FAILED'
                ? 'The simulated payment failed. No stock was deducted; the order reservation remains in place.'
                : 'The simulation session expired. No stock was deducted; the reservation remains in place.'}
          </p>
        )}
      </div>

      <p className="simulated-payment-footnote">
        No bank, payment network, or external payment provider is connected.
      </p>
    </section>
  )
}
