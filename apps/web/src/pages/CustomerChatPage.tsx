import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import {
  ArrowUp,
  Check,
  CircleAlert,
  LoaderCircle,
  RotateCcw,
} from 'lucide-react'
import {
  customerChatApi,
  InventoryApiError,
} from '../lib/mcpInventoryApi'
import type {
  CustomerChatApi,
  OrderParseOutput,
} from '../types/orders'
import {
  OrderInputValidationError,
  OrderResponseValidationError,
  validateOrderParseOutput,
  validateOrderText,
} from '../types/orders'
import './CustomerChatPage.css'

interface CustomerChatPageProps {
  api?: CustomerChatApi
}

type ConversationEntry =
  | { id: string; sender: 'customer'; text: string }
  | { id: string; sender: 'assistant'; output: OrderParseOutput }

interface ChatError {
  message: string
  retryable: boolean
}

function messageForError(error: unknown): string {
  if (error instanceof OrderInputValidationError) return error.message
  if (error instanceof OrderResponseValidationError) {
    return 'The parser response could not be verified. Your message is still here; retry or edit it.'
  }
  if (error instanceof InventoryApiError) {
    if (error.kind === 'timeout') {
      return 'The local parser took too long to respond. Your message is still here; retry when ready.'
    }
    if (error.kind === 'connection') {
      return 'Could not reach the local order service. Your message is still here; retry when it is available.'
    }
    if (error.kind === 'protocol') {
      return 'The order service returned a response we could not verify. Your message is still here; retry.'
    }
    return 'The local parser could not complete this request. Check that the MCP server and local Ollama are available, then retry.'
  }

  return 'Could not complete local parsing. Your message is still here; retry or edit it.'
}

export function CustomerChatPage({ api = customerChatApi }: CustomerChatPageProps) {
  const [draft, setDraft] = useState('')
  const [entries, setEntries] = useState<ConversationEntry[]>([])
  const [pending, setPending] = useState(false)
  const [submitError, setSubmitError] = useState<ChatError | null>(null)
  const [confirmationChecked, setConfirmationChecked] = useState(false)
  const [confirmedEntryId, setConfirmedEntryId] = useState<string | null>(null)
  const requestInFlight = useRef(false)
  const messageSequence = useRef(0)
  const composerId = useId()
  const hintId = useId()
  const errorId = useId()
  const formRef = useRef<HTMLFormElement>(null)

  useEffect(() => {
    const previousTitle = document.title
    document.title = 'Order from this shop | Vyapaar Agent'
    return () => {
      document.title = previousTitle
    }
  }, [])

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
    setPending(true)
    setSubmitError(null)
    setConfirmationChecked(false)
    setConfirmedEntryId(null)

    try {
      const output = validateOrderParseOutput(await api.parseCustomerOrder(orderText))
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
    } catch (error) {
      setSubmitError({ message: messageForError(error), retryable: true })
    } finally {
      requestInFlight.current = false
      setPending(false)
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

  return (
    <div className="customer-chat-page">
      <a className="chat-skip-link" href="#customer-chat-main">Skip to order chat</a>
      <header className="chat-topbar">
        <a className="chat-brand" href="/" aria-label="Vyapaar Agent home">
          <span className="chat-brand-mark" aria-hidden="true">v.</span>
          <span>Vyapaar Agent</span>
        </a>
        <a className="chat-home-link" href="/">Shop inventory</a>
      </header>

      <main id="customer-chat-main" className="chat-main">
        <section className="chat-intro" aria-labelledby="chat-title">
          <h1 id="chat-title">Order from this shop</h1>
          <p>
            Write what you need in Hindi, Hinglish, or English. The local parser
            will only return product and quantity details it can verify from
            your message.
          </p>
        </section>

        <section className="chat-panel" aria-label="Customer order conversation" aria-busy={pending}>
          <div className="chat-panel-heading">
            <div>
              <h2>Order chat</h2>
              <p>Your message is sent to the local order parser when you submit.</p>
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

              return (
                <div className="chat-message chat-message--assistant" key={entry.id}>
                  <div className="assistant-mark" aria-hidden="true">v.</div>
                  <div className="assistant-content">
                    <p className="assistant-response">{entry.output.message}</p>

                    {entry.output.status === 'parsed' ? (
                      <section className="order-summary" aria-label="Parsed order summary">
                        <h3>Items identified</h3>
                        <ol>
                          {entry.output.items.map((item, index) => (
                            <li className="order-summary-item" key={`${entry.id}-${index}`}>
                              <div className="summary-item-heading">
                                <span className="summary-product">{item.product_name}</span>
                                <span className="summary-quantity">
                                  {item.quantity}
                                  {item.unit ? ` ${item.unit}` : ''}
                                </span>
                              </div>
                              <p>
                                Product wording: <bdi>{item.product_evidence}</bdi>
                              </p>
                              <p>
                                Quantity wording: <bdi>{item.quantity_evidence}</bdi>
                              </p>
                              {item.unit !== null && item.unit_evidence !== null ? (
                                <p>
                                  Unit wording: <bdi>{item.unit_evidence}</bdi>
                                </p>
                              ) : (
                                <p className="unit-not-stated">Unit not specified</p>
                              )}
                            </li>
                          ))}
                        </ol>
                        <p className="catalogue-disclaimer">
                          This is a parsing draft only. Prices, stock, availability,
                          totals, and order status have not been checked.
                        </p>
                      </section>
                    ) : (
                      <p className="clarification-note">
                        No items were accepted from this message. Edit the text
                        below and send it again.
                      </p>
                    )}

                    {entry.output.status === 'parsed'
                      && entry.id === latestAssistantId && (
                        <fieldset className="confirmation-panel">
                          <legend>Confirm the parsed details</legend>
                          <p>
                            Confirming here only acknowledges this draft. It does
                            not save or place an order.
                          </p>
                          {confirmedEntryId === entry.id ? (
                            <p className="confirmation-status" role="status">
                              <Check size={17} aria-hidden="true" />
                              Details confirmed for this chat session. No order has
                              been saved or placed.
                            </p>
                          ) : (
                            <div className="confirmation-actions">
                              <label>
                                <input
                                  checked={confirmationChecked}
                                  onChange={(event) => setConfirmationChecked(event.target.checked)}
                                  disabled={pending}
                                  type="checkbox"
                                />
                                These details match what I meant
                              </label>
                              <button
                                className="chat-confirm-button"
                                disabled={!confirmationChecked || pending}
                                onClick={() => setConfirmedEntryId(entry.id)}
                                type="button"
                              >
                                Confirm details
                              </button>
                            </div>
                          )}
                        </fieldset>
                      )}
                  </div>
                </div>
              )
            })}

            {pending && (
              <p className="chat-pending" role="status">
                <LoaderCircle className="chat-spinner" size={17} aria-hidden="true" />
                Waiting for a response from the local order parser...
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
                  ? 'Parsing...'
                  : submitError?.retryable
                    ? 'Retry parsing'
                    : 'Send order'}
              </button>
            </div>
          </form>
        </section>
      </main>

      <footer className="chat-footer">
        This chat stays in this browser session. Confirming details does not
        create or save an order.
      </footer>
    </div>
  )
}
