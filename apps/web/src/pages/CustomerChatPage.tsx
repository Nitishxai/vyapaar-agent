import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import {
  ArrowUp,
  Check,
  CircleAlert,
  FileDown,
  LoaderCircle,
  RotateCcw,
} from 'lucide-react'
import {
  customerChatApi,
  InventoryApiError,
} from '../lib/mcpInventoryApi'
import { paymentApi as defaultPaymentApi } from '../lib/paymentApi'
import { SimulatedPaymentPage } from './SimulatedPaymentPage'
import type {
  CustomerChatApi,
  OrderActionResult,
  OrderDraftResult,
  PersistedOrder,
} from '../types/orders'
import type {
  InvoiceMetadata,
  PaymentSimulationApi,
  SimulatedPaymentSession,
} from '../types/payments'
import {
  OrderInputValidationError,
  OrderResponseValidationError,
  validateOrderActionResult,
  validateOrderDraftResult,
  validateOrderText,
} from '../types/orders'
import './CustomerChatPage.css'

interface CustomerChatPageProps {
  api?: CustomerChatApi
  paymentApi?: PaymentSimulationApi
}

type ConversationEntry =
  | { id: string; sender: 'customer'; text: string }
  | {
    id: string
    sender: 'assistant'
    output: OrderDraftResult
    paymentSession?: SimulatedPaymentSession
    paymentIdempotencyKey?: string
  }

interface ChatError {
  message: string
  retryable: boolean
}

function messageForError(error: unknown): string {
  if (error instanceof OrderInputValidationError) return error.message
  if (error instanceof OrderResponseValidationError) {
    return 'The order service response could not be verified. Your message is still here; retry or edit it.'
  }
  if (error instanceof InventoryApiError) {
    if (error.kind === 'timeout') {
      return 'The local order service took too long to respond. Your message is still here; retry when ready.'
    }
    if (error.kind === 'connection') {
      return 'Could not reach the local order service. Your message is still here; retry when it is available.'
    }
    if (error.kind === 'protocol') {
      return 'The order service returned a response we could not verify. Your message is still here; retry.'
    }
    return 'The local order service could not complete this request. Check that the MCP server and local Ollama are available, then retry.'
  }

  return 'Could not complete the local order request. Your message is still here; retry or edit it.'
}

function makeIdempotencyKey(): string {
  if (!globalThis.crypto?.randomUUID) {
    throw new Error('Secure request IDs are unavailable in this browser.')
  }
  return globalThis.crypto.randomUUID()
}

function formatRupees(paise: number): string {
  const rupees = Math.floor(paise / 100).toLocaleString('en-IN')
  const cents = String(paise % 100).padStart(2, '0')
  return `₹${rupees}.${cents}`
}

export function CustomerChatPage({
  api = customerChatApi,
  paymentApi = defaultPaymentApi,
}: CustomerChatPageProps) {
  const [draft, setDraft] = useState('')
  const [entries, setEntries] = useState<ConversationEntry[]>([])
  const [pendingAction, setPendingAction] = useState<'draft' | 'confirm' | 'release' | null>(null)
  const [submitError, setSubmitError] = useState<ChatError | null>(null)
  const [actionErrors, setActionErrors] = useState<Record<number, string>>({})
  const [invoices, setInvoices] = useState<Record<number, InvoiceMetadata>>({})
  const [invoiceLoadingOrderId, setInvoiceLoadingOrderId] = useState<number | null>(null)
  const [downloadingInvoiceOrderId, setDownloadingInvoiceOrderId] = useState<number | null>(null)
  const [invoiceErrors, setInvoiceErrors] = useState<Record<number, string>>({})
  const [confirmationChecked, setConfirmationChecked] = useState(false)
  const [releaseChecked, setReleaseChecked] = useState(false)
  const [activePayment, setActivePayment] = useState<{
    entryId: string
    order: PersistedOrder
  } | null>(null)
  const requestInFlight = useRef(false)
  const invoiceRequestInFlight = useRef(new Set<number>())
  const invoiceCheckedKeys = useRef(new Set<string>())
  const draftRequest = useRef<{ orderText: string; key: string } | null>(null)
  const confirmationKeys = useRef(new Map<number, string>())
  const releaseKeys = useRef(new Map<number, string>())
  const messageSequence = useRef(0)
  const composerId = useId()
  const hintId = useId()
  const errorId = useId()
  const formRef = useRef<HTMLFormElement>(null)
  const pending = pendingAction !== null

  useEffect(() => {
    const previousTitle = document.title
    document.title = 'Order from this shop | Vyapaar Agent'
    return () => {
      document.title = previousTitle
    }
  }, [])

  const checkInvoiceEligibility = useCallback(async (
    orderId: number,
    paymentSession: SimulatedPaymentSession,
    paymentIdempotencyKey: string | undefined,
  ) => {
    if (
      !paymentApi.issueOrGetInvoice
      || !paymentApi.downloadInvoicePdf
      || !paymentIdempotencyKey
      || invoiceRequestInFlight.current.has(orderId)
    ) {
      return
    }
    invoiceRequestInFlight.current.add(orderId)
    setInvoiceLoadingOrderId(orderId)
    setInvoiceErrors((current) => {
      const next = { ...current }
      delete next[orderId]
      return next
    })
    try {
      const metadata = await paymentApi.issueOrGetInvoice(
        orderId,
        paymentSession.id,
        paymentSession.simulated_reference,
        paymentIdempotencyKey,
      )
      setInvoices((current) => ({ ...current, [orderId]: metadata }))
    } catch (cause) {
      const message = cause instanceof Error
        ? cause.message
        : 'Invoice download is currently unavailable for this order.'
      setInvoiceErrors((current) => ({ ...current, [orderId]: message }))
    } finally {
      invoiceRequestInFlight.current.delete(orderId)
      setInvoiceLoadingOrderId((current) => (current === orderId ? null : current))
    }
  }, [paymentApi])

  useEffect(() => {
    if (!paymentApi.issueOrGetInvoice || !paymentApi.downloadInvoicePdf) return
    for (const entry of entries) {
      if (entry.sender !== 'assistant') continue
      const order = entry.output.order
      const session = entry.paymentSession
      if (
        order
        && (order.status === 'paid' || order.status === 'confirmed')
        && session?.status === 'PAID_SIMULATED'
      ) {
        const key = `${order.order_id}:${session.id}:${order.status}`
        if (!invoiceCheckedKeys.current.has(key)) {
          invoiceCheckedKeys.current.add(key)
          void checkInvoiceEligibility(order.order_id, session, entry.paymentIdempotencyKey)
        }
      }
    }
  }, [entries, paymentApi, checkInvoiceEligibility])

  async function handleDownloadInvoice(orderId: number) {
    const invoice = invoices[orderId]
    if (
      !invoice?.invoice_access_token
      || !paymentApi.downloadInvoicePdf
      || invoiceRequestInFlight.current.has(orderId)
    ) {
      return
    }
    invoiceRequestInFlight.current.add(orderId)
    setDownloadingInvoiceOrderId(orderId)
    setInvoiceErrors((current) => {
      const next = { ...current }
      delete next[orderId]
      return next
    })
    try {
      const { blob, filename } = await paymentApi.downloadInvoicePdf(
        orderId,
        invoice.invoice_access_token,
      )
      if (typeof URL.createObjectURL === 'function') {
        const objectUrl = URL.createObjectURL(blob)
        const anchor = document.createElement('a')
        anchor.href = objectUrl
        anchor.download = filename
        document.body.appendChild(anchor)
        anchor.click()
        anchor.remove()
        URL.revokeObjectURL(objectUrl)
      }
    } catch (cause) {
      const message = cause instanceof Error
        ? cause.message
        : 'Could not download the invoice PDF.'
      setInvoiceErrors((current) => ({ ...current, [orderId]: message }))
    } finally {
      invoiceRequestInFlight.current.delete(orderId)
      setDownloadingInvoiceOrderId((current) => (current === orderId ? null : current))
    }
  }

  async function submitOrder() {
    if (requestInFlight.current) return

    let orderText: string
    try {
      orderText = validateOrderText(draft)
    } catch (error) {
      setSubmitError({ message: messageForError(error), retryable: false })
      return
    }

    requestInFlight.current = true
    setPendingAction('draft')
    setSubmitError(null)
    setConfirmationChecked(false)
    setReleaseChecked(false)

    try {
      const request = draftRequest.current?.orderText === orderText
        ? draftRequest.current
        : { orderText, key: makeIdempotencyKey() }
      draftRequest.current = request
      const output = validateOrderDraftResult(
        await api.createOrderDraft(orderText, request.key),
      )
      messageSequence.current += 1
      const customerId = `customer-${messageSequence.current}`
      messageSequence.current += 1
      const assistantId = `assistant-${messageSequence.current}`
      setEntries((current) => [
        ...current,
        { id: customerId, sender: 'customer', text: orderText },
        { id: assistantId, sender: 'assistant', output },
      ])
      setDraft(output.status === 'needs_clarification' ? orderText : '')
      draftRequest.current = null
    } catch (error) {
      setSubmitError({ message: messageForError(error), retryable: true })
    } finally {
      requestInFlight.current = false
      setPendingAction(null)
    }
  }

  function updateOrder(entryId: string, order: PersistedOrder) {
    setEntries((current) => current.map((entry) => (
      entry.id === entryId && entry.sender === 'assistant'
        ? { ...entry, output: { ...entry.output, order } }
        : entry
    )))
  }

  const updatePaymentSession = useCallback((
    entryId: string,
    paymentSession: SimulatedPaymentSession,
  ) => {
    setEntries((current) => current.map((entry) => (
      entry.id === entryId && entry.sender === 'assistant'
        ? { ...entry, paymentSession }
        : entry
    )))
  }, [])

  const updatePaymentIdempotencyKey = useCallback((entryId: string, key: string) => {
    setEntries((current) => current.map((entry) => (
      entry.id === entryId && entry.sender === 'assistant'
        ? { ...entry, paymentIdempotencyKey: key }
        : entry
    )))
  }, [])

  function startPaymentSimulation(
    entryId: string,
    order: PersistedOrder,
    startNewSession = false,
  ) {
    if (startNewSession) {
      setEntries((current) => current.map((entry) => (
        entry.id === entryId && entry.sender === 'assistant'
          ? {
            ...entry,
            paymentSession: undefined,
            paymentIdempotencyKey: undefined,
          }
          : entry
      )))
    }
    setActivePayment({ entryId, order })
  }

  async function confirmOrder(entryId: string, order: PersistedOrder) {
    if (requestInFlight.current) return
    requestInFlight.current = true
    setPendingAction('confirm')
    setActionErrors((current) => ({ ...current, [order.order_id]: '' }))

    try {
      const key = confirmationKeys.current.get(order.order_id) ?? makeIdempotencyKey()
      confirmationKeys.current.set(order.order_id, key)
      const result: OrderActionResult = validateOrderActionResult(
        await api.confirmOrder(order.order_id, key),
      )
      if (result.order.order_id !== order.order_id || result.order.status !== 'confirmed') {
        throw new OrderResponseValidationError()
      }
      updateOrder(entryId, result.order)
      setActivePayment({ entryId, order: result.order })
      confirmationKeys.current.delete(order.order_id)
      setConfirmationChecked(false)
      setSubmitError(null)
    } catch (error) {
      setActionErrors((current) => ({
        ...current,
        [order.order_id]: messageForError(error),
      }))
    } finally {
      requestInFlight.current = false
      setPendingAction(null)
    }
  }

  async function releaseReservation(entryId: string, order: PersistedOrder) {
    if (requestInFlight.current) return
    requestInFlight.current = true
    setPendingAction('release')
    setActionErrors((current) => ({ ...current, [order.order_id]: '' }))

    try {
      const key = releaseKeys.current.get(order.order_id) ?? makeIdempotencyKey()
      releaseKeys.current.set(order.order_id, key)
      const result: OrderActionResult = validateOrderActionResult(
        await api.releaseOrderReservation(order.order_id, key),
      )
      if (result.order.order_id !== order.order_id || result.order.status !== 'cancelled') {
        throw new OrderResponseValidationError()
      }
      updateOrder(entryId, result.order)
      releaseKeys.current.delete(order.order_id)
      setReleaseChecked(false)
      setSubmitError(null)
    } catch (error) {
      setActionErrors((current) => ({
        ...current,
        [order.order_id]: messageForError(error),
      }))
    } finally {
      requestInFlight.current = false
      setPendingAction(null)
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void submitOrder()
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      formRef.current?.requestSubmit()
    }
  }

  const latestAssistantId = [...entries]
    .reverse()
    .find((entry) => entry.sender === 'assistant')?.id
  const activeAssistant = activePayment
    ? entries.find((entry) => entry.id === activePayment.entryId && entry.sender === 'assistant')
    : undefined

  return (
    <div className="customer-chat-page">
      <a className="chat-skip-link" href="#customer-chat-main">
        {activePayment ? 'Skip to payment simulation' : 'Skip to order chat'}
      </a>
      <header className="chat-topbar">
        <a className="chat-brand" href="/" aria-label="Vyapaar Agent home">
          <span className="chat-brand-mark" aria-hidden="true">v.</span>
          <span>Vyapaar Agent</span>
        </a>
        <a className="chat-home-link" href="/">Shop inventory</a>
      </header>

      <main id="customer-chat-main" className="chat-main">
        {activePayment ? (
          <SimulatedPaymentPage
            api={paymentApi}
            initialIdempotencyKey={
              activeAssistant?.sender === 'assistant'
                ? activeAssistant.paymentIdempotencyKey
                : undefined
            }
            initialSession={
              activeAssistant?.sender === 'assistant'
                ? activeAssistant.paymentSession ?? null
                : null
            }
            onBack={() => setActivePayment(null)}
            onIdempotencyKeyChange={(key) => (
              updatePaymentIdempotencyKey(activePayment.entryId, key)
            )}
            onPaymentChange={(session) => (
              updatePaymentSession(activePayment.entryId, session)
            )}
            order={activePayment.order}
          />
        ) : (
          <>
        <section className="chat-intro" aria-labelledby="chat-title">
          <h1 id="chat-title">Order from this shop</h1>
          <p>
            Write what you need in Hindi, Hinglish, or English. Review the
            catalogue match and total before you explicitly confirm an order.
          </p>
        </section>

        <section className="chat-panel" aria-label="Customer order conversation" aria-busy={pending}>
          <div className="chat-panel-heading">
            <div>
              <h2>Order chat</h2>
              <p>Your request is matched and priced by the local order service.</p>
            </div>
            <span className="chat-local-badge">Local processing</span>
          </div>

          <div
            className="chat-transcript"
            role="log"
            aria-label="Conversation"
            aria-live="polite"
            aria-relevant="additions"
          >
            {entries.length === 0 && !pending && (
              <p className="chat-empty">
                Your conversation will appear here after you send an order.
              </p>
            )}

            {entries.map((entry) => {
              if (entry.sender === 'customer') {
                return (
                  <div className="chat-message chat-message--customer" key={entry.id}>
                    <p className="customer-bubble">{entry.text}</p>
                  </div>
                )
              }

              const order = entry.output.order
              return (
                <div className="chat-message chat-message--assistant" key={entry.id}>
                  <div className="assistant-mark" aria-hidden="true">v.</div>
                  <div className="assistant-content">
                    <p className="assistant-response">{entry.output.message}</p>

                    {entry.output.status === 'draft' && order ? (
                      <section className="order-summary" aria-label="Order draft summary">
                        <h3>Order draft #{order.order_id}</h3>
                        <ol>
                          {order.items.map((item, index) => (
                            <li className="order-summary-item" key={`${entry.id}-${index}`}>
                              <div className="summary-item-heading">
                                <span className="summary-product">{item.product_name}</span>
                                <span className="summary-quantity">
                                  {item.quantity}
                                  {item.unit ? ` ${item.unit}` : ''}
                                </span>
                              </div>
                              <p>
                                Catalogue price: {formatRupees(item.unit_price_paise)}
                              </p>
                              <p>
                                Line total: {formatRupees(item.line_total_paise)}
                              </p>
                            </li>
                          ))}
                        </ol>
                        <p className="order-total">
                          <span>Order total</span>
                          <strong>{formatRupees(order.total_paise)}</strong>
                        </p>
                        <p className="catalogue-disclaimer">
                          Prices are snapshots from the catalogue. Confirmation reserves
                          stock. F07 payment simulation records a test outcome only and
                          does not deduct inventory.
                        </p>

                        {order.status === 'draft'
                          && entry.id === latestAssistantId && (
                            <fieldset className="confirmation-panel">
                              <legend>Customer confirmation</legend>
                              <p>
                                Review every item and the total. Nothing is reserved
                                until you confirm.
                              </p>
                              <div className="confirmation-actions">
                                <label>
                                  <input
                                    checked={confirmationChecked}
                                    onChange={(event) => setConfirmationChecked(event.target.checked)}
                                    disabled={pending}
                                    type="checkbox"
                                  />
                                  I approve these items and this total
                                </label>
                                <button
                                  className="chat-confirm-button"
                                  disabled={!confirmationChecked || pending}
                                  onClick={() => confirmOrder(entry.id, order)}
                                  type="button"
                                >
                                  {pendingAction === 'confirm' ? 'Confirming...' : 'Confirm order'}
                                </button>
                              </div>
                            </fieldset>
                          )}

                        {order.status === 'confirmed' && (
                          <fieldset className="confirmation-panel">
                            <legend>Order confirmed</legend>
                            <p className="confirmation-status" role="status">
                              <Check size={17} aria-hidden="true" />
                              Stock is reserved. Payment simulation will not deduct
                              inventory in F07.
                            </p>
                            {entry.paymentSession && (
                              <p className="confirmation-status" role="status">
                                Payment simulation status: {entry.paymentSession.status}.
                              </p>
                            )}
                            <div className="confirmation-actions">
                              {entry.paymentSession?.status !== 'PAID_SIMULATED' && (
                                <button
                                  className="chat-confirm-button"
                                  disabled={pending}
                                  onClick={() => startPaymentSimulation(
                                    entry.id,
                                    order,
                                    entry.paymentSession?.status === 'PAYMENT_FAILED'
                                      || entry.paymentSession?.status === 'EXPIRED',
                                  )}
                                  type="button"
                                >
                                  {entry.paymentSession?.status === 'PENDING'
                                    ? 'Continue payment simulation'
                                    : entry.paymentSession
                                      ? 'Start another payment simulation'
                                      : 'Start payment simulation'}
                                </button>
                              )}
                            </div>
                            {entry.paymentSession?.status === 'PAID_SIMULATED' && (
                              <div className="invoice-section">
                                <p className="confirmation-status" role="status">
                                  Success was simulated only. The stock reservation remains
                                  until F08 stock finalization is committed.
                                </p>
                                {paymentApi.issueOrGetInvoice && paymentApi.downloadInvoicePdf && (
                                  <div className="confirmation-actions">
                                    {invoiceLoadingOrderId === order.order_id && (
                                      <p className="confirmation-status" role="status">
                                        <LoaderCircle className="chat-spinner" size={16} aria-hidden="true" />
                                        Checking invoice eligibility...
                                      </p>
                                    )}
                                    {invoices[order.order_id] && (
                                      <>
                                        <p className="confirmation-status" role="status">
                                          Invoice reference:{' '}
                                          <strong>{invoices[order.order_id].invoice_number}</strong>
                                          {' '}— SIMULATED — NO REAL MONEY TRANSFERRED
                                        </p>
                                        <button
                                          className="chat-confirm-button"
                                          disabled={downloadingInvoiceOrderId === order.order_id}
                                          onClick={() => void handleDownloadInvoice(order.order_id)}
                                          type="button"
                                        >
                                          <FileDown size={17} aria-hidden="true" />
                                          {downloadingInvoiceOrderId === order.order_id
                                            ? 'Preparing PDF invoice...'
                                            : 'Download Invoice PDF'}
                                        </button>
                                      </>
                                    )}
                                    {invoiceErrors[order.order_id] && (
                                      <p className="chat-error" role="alert">
                                        <CircleAlert size={18} aria-hidden="true" />
                                        {invoiceErrors[order.order_id]}
                                      </p>
                                    )}
                                  </div>
                                )}
                              </div>
                            )}
                            {entry.paymentSession?.status !== 'PENDING'
                              && entry.paymentSession?.status !== 'PAID_SIMULATED' && (
                                <div className="confirmation-actions">
                                  <label>
                                    <input
                                      checked={releaseChecked}
                                      onChange={(event) => setReleaseChecked(event.target.checked)}
                                      disabled={pending}
                                      type="checkbox"
                                    />
                                    Cancel this order and release its reservation
                                  </label>
                                  <button
                                    className="chat-secondary-button"
                                    disabled={!releaseChecked || pending}
                                    onClick={() => releaseReservation(entry.id, order)}
                                    type="button"
                                  >
                                    {pendingAction === 'release'
                                      ? 'Releasing...'
                                      : 'Cancel and release stock'}
                                  </button>
                                </div>
                              )}
                          </fieldset>
                        )}

                        {order.status === 'paid' && (
                          <div className="invoice-section">
                            <p className="confirmation-status" role="status">
                              <Check size={17} aria-hidden="true" />
                              This order is already marked paid in its persisted record.
                            </p>
                            {entry.paymentSession?.status === 'PAID_SIMULATED'
                              && paymentApi.issueOrGetInvoice
                              && paymentApi.downloadInvoicePdf && (
                                <div className="confirmation-actions">
                                  {invoiceLoadingOrderId === order.order_id && (
                                    <p className="confirmation-status" role="status">
                                      <LoaderCircle className="chat-spinner" size={16} aria-hidden="true" />
                                      Checking invoice eligibility...
                                    </p>
                                  )}
                                  {invoices[order.order_id] && (
                                    <>
                                      <p className="confirmation-status" role="status">
                                        Invoice reference:{' '}
                                        <strong>{invoices[order.order_id].invoice_number}</strong>
                                        {' '}— SIMULATED — NO REAL MONEY TRANSFERRED
                                      </p>
                                      <button
                                        className="chat-confirm-button"
                                        disabled={downloadingInvoiceOrderId === order.order_id}
                                        onClick={() => void handleDownloadInvoice(order.order_id)}
                                        type="button"
                                      >
                                        <FileDown size={17} aria-hidden="true" />
                                        {downloadingInvoiceOrderId === order.order_id
                                          ? 'Preparing PDF invoice...'
                                          : 'Download Invoice PDF'}
                                      </button>
                                    </>
                                  )}
                                  {invoiceErrors[order.order_id] && (
                                    <p className="chat-error" role="alert">
                                      <CircleAlert size={18} aria-hidden="true" />
                                      {invoiceErrors[order.order_id]}
                                    </p>
                                  )}
                                </div>
                              )}
                          </div>
                        )}
                        {order.status === 'cancelled' && (
                          <p className="confirmation-status" role="status">
                            Reservation released; this order is cancelled.
                          </p>
                        )}
                        {actionErrors[order.order_id] && (
                          <p className="chat-error" role="alert">
                            <CircleAlert size={18} aria-hidden="true" />
                            {actionErrors[order.order_id]}
                          </p>
                        )}
                      </section>
                    ) : (
                      <div className="clarification-note">
                        <p>
                          No order was saved. Edit the text below and send it again.
                        </p>
                        {entry.output.unresolved_items.length > 0 && (
                          <ul>
                            {entry.output.unresolved_items.map((item, index) => (
                              <li key={`${entry.id}-unresolved-${index}`}>
                                <bdi>{item.product_name}</bdi>
                                {item.reason === 'unknown'
                                  ? ' was not found in the catalogue.'
                                  : ' matches multiple catalogue products.'}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )
            })}

            {pending && (
              <p className="chat-pending" role="status">
                <LoaderCircle className="chat-spinner" size={17} aria-hidden="true" />
                {pendingAction === 'draft'
                  ? 'Matching products and creating a priced draft...'
                  : pendingAction === 'confirm'
                    ? 'Checking stock and reserving your order...'
                    : 'Releasing the stock reservation...'}
              </p>
            )}
          </div>

          <form className="chat-composer" onSubmit={handleSubmit} ref={formRef}>
            {submitError && (
              <div className="chat-error" id={errorId} role="alert">
                <CircleAlert size={18} aria-hidden="true" />
                <p>{submitError.message}</p>
              </div>
            )}

            <label className="composer-label" htmlFor={composerId}>Your order</label>
            <p className="composer-hint" id={hintId}>
              Up to 4,000 characters. Press Enter to send, or Shift+Enter for a new line.
            </p>
            <textarea
              aria-describedby={submitError ? `${hintId} ${errorId}` : hintId}
              aria-required="true"
              disabled={pending}
              id={composerId}
              onChange={(event) => {
                setDraft(event.target.value)
                if (draftRequest.current?.orderText !== event.target.value) {
                  draftRequest.current = null
                }
                setSubmitError(null)
              }}
              onKeyDown={handleComposerKeyDown}
              placeholder="For example: 2 kg chawal aur 1 Maggi"
              value={draft}
            />
            <div className="composer-footer">
              <p>Hindi · Hinglish · English</p>
              <button className="chat-send-button" disabled={pending} type="submit">
                {pending ? (
                  <LoaderCircle className="chat-spinner" size={18} aria-hidden="true" />
                ) : submitError?.retryable ? (
                  <RotateCcw size={17} aria-hidden="true" />
                ) : (
                  <ArrowUp size={18} aria-hidden="true" />
                )}
                {pending
                  ? pendingAction === 'draft' ? 'Creating draft...' : pendingAction === 'confirm' ? 'Confirming...' : 'Releasing...'
                  : submitError?.retryable
                        ? 'Retry order request'
                        : 'Send order'}
              </button>
            </div>
          </form>
        </section>
          </>
        )}
      </main>

      <footer className="chat-footer">
        Order and simulation records are stored locally in SQLite. No real payment
        provider is connected and no money is transferred.
      </footer>
    </div>
  )
}
