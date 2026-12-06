import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { InventoryApiError } from '../lib/mcpInventoryApi'
import { CustomerChatPage } from '../pages/CustomerChatPage'
import {
  OrderResponseValidationError,
  type CustomerChatApi,
  type OrderParseOutput,
} from '../types/orders'

const parsedOutput: OrderParseOutput = {
  status: 'parsed',
  items: [
    {
      product_name: 'chawal',
      quantity: 2,
      product_evidence: 'chawal',
      quantity_evidence: '2',
      unit: 'kg',
      unit_evidence: 'kg',
    },
    {
      product_name: 'Maggi',
      quantity: 1,
      product_evidence: 'Maggi',
      quantity_evidence: '1',
      unit: null,
      unit_evidence: null,
    },
  ],
  message: 'Order details were extracted from the provided text; verify before use.',
}

const clarificationOutput: OrderParseOutput = {
  status: 'needs_clarification',
  items: [],
  message: 'I could not safely verify every product, quantity, and unit in that order.',
}

function createApi(
  implementation: (orderText: string) => Promise<OrderParseOutput>,
): CustomerChatApi & { parseCustomerOrder: ReturnType<typeof vi.fn> } {
  return { parseCustomerOrder: vi.fn(implementation) }
}

describe('Customer order chat', () => {
  it('sends Hindi, Hinglish, and English messages unchanged to the parser', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => parsedOutput)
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
        expect(api.parseCustomerOrder).toHaveBeenLastCalledWith(message)
      })
    }

    expect(api.parseCustomerOrder).toHaveBeenCalledTimes(3)
  })

  it('shows only parser-returned items and preserves quantity and unit evidence', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => parsedOutput)
    render(<CustomerChatPage api={api} />)

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal aur 1 Maggi')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    expect(await screen.findByText(parsedOutput.message)).toBeInTheDocument()
    const summary = screen.getByRole('region', { name: 'Parsed order summary' })
    expect(within(summary).getAllByText('chawal')).toHaveLength(2)
    expect(within(summary).getAllByText('Maggi')).toHaveLength(2)
    expect(within(summary).getByText('2 kg')).toBeInTheDocument()
    expect(within(summary).getByText('kg')).toBeInTheDocument()
    expect(within(summary).getByText('Unit not specified')).toBeInTheDocument()
    expect(within(summary).getByText(/Prices, stock, availability, totals/)).toBeInTheDocument()
  })

  it('offers clarification without showing partial items and keeps the original text editable', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => clarificationOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })

    await user.type(composer, 'Add 2 tea and 3 coffee')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    expect(await screen.findByText(clarificationOutput.message)).toBeInTheDocument()
    expect(screen.getByText(/No items were accepted from this message/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Parsed order summary' })).not.toBeInTheDocument()
    expect(composer).toHaveValue('Add 2 tea and 3 coffee')
  })

  it('rejects blank and overlong messages before contacting MCP', async () => {
    const api = createApi(async () => parsedOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })
    const form = composer.closest('form')
    if (!form) throw new Error('The chat composer form was not rendered')

    fireEvent.submit(form)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Enter an order between 3 and 4,000 characters.',
    )
    expect(screen.getByRole('button', { name: 'Send order' })).toBeEnabled()
    expect(api.parseCustomerOrder).not.toHaveBeenCalled()

    fireEvent.change(composer, { target: { value: '2 tea' } })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send order' })).toBeEnabled()

    fireEvent.change(composer, { target: { value: 'x'.repeat(4001) } })
    fireEvent.submit(form)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Enter an order between 3 and 4,000 characters.',
    )
    expect(api.parseCustomerOrder).not.toHaveBeenCalled()
  })

  it('rejects control characters without altering Hindi text', async () => {
    const api = createApi(async () => parsedOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })
    const form = composer.closest('form')
    if (!form) throw new Error('The chat composer form was not rendered')

    fireEvent.change(composer, { target: { value: 'चाय\u0000 दो' } })
    fireEvent.submit(form)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Remove unsupported control characters from the order.',
    )
    expect(api.parseCustomerOrder).not.toHaveBeenCalled()
  })

  it('shows an honest timeout error, preserves the message, and retries only on request', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => parsedOutput)
    api.parseCustomerOrder
      .mockRejectedValueOnce(new InventoryApiError('timeout', 'timeout'))
      .mockResolvedValueOnce(parsedOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })
    const orderText = '2 kg chawal'

    await user.type(composer, orderText)
    await user.click(screen.getByRole('button', { name: 'Send order' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The local parser took too long to respond.',
    )
    expect(composer).toHaveValue(orderText)

    await user.click(screen.getByRole('button', { name: 'Retry parsing' }))
    expect(await screen.findByRole('region', { name: 'Parsed order summary' })).toBeInTheDocument()
    expect(api.parseCustomerOrder).toHaveBeenNthCalledWith(1, orderText)
    expect(api.parseCustomerOrder).toHaveBeenNthCalledWith(2, orderText)
  })

  it('does not expose server error details such as local paths', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => {
      throw new InventoryApiError('C:\\private\\secret\\ollama.log', 'server')
    })
    render(<CustomerChatPage api={api} />)

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Check that the MCP server and local Ollama are available')
    expect(alert).not.toHaveTextContent('ollama.log')
  })

  it('keeps the send action disabled while parsing and blocks duplicate requests', async () => {
    const user = userEvent.setup()
    let resolveOrder!: (output: OrderParseOutput) => void
    const api = createApi(() => new Promise((resolve) => {
      resolveOrder = resolve
    }))
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })
    await user.type(composer, '2 kg chawal')
    const submit = screen.getByRole('button', { name: 'Send order' })
    await user.click(submit)

    expect(submit).toBeDisabled()
    expect(composer).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent(
      'Waiting for a response from the local order parser',
    )

    const form = composer.closest('form')
    if (!form) throw new Error('The chat composer form was not rendered')
    fireEvent.submit(form)
    expect(api.parseCustomerOrder).toHaveBeenCalledTimes(1)

    resolveOrder(parsedOutput)
    expect(await screen.findByRole('region', { name: 'Parsed order summary' })).toBeInTheDocument()
  })

  it('confirms parsed details locally without creating an order', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => parsedOutput)
    render(<CustomerChatPage api={api} />)

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal')
    await user.click(screen.getByRole('button', { name: 'Send order' }))
    const checkbox = await screen.findByRole('checkbox', {
      name: 'These details match what I meant',
    })
    const confirmButton = screen.getByRole('button', { name: 'Confirm details' })
    expect(confirmButton).toBeDisabled()

    await user.click(checkbox)
    await user.click(confirmButton)
    expect(await screen.findByRole('status')).toHaveTextContent(
      'No order has been saved or placed.',
    )
    expect(api.parseCustomerOrder).toHaveBeenCalledOnce()
  })

  it('renders customer input as text, not executable markup', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => parsedOutput)
    render(<CustomerChatPage api={api} />)
    const unsafeText = '<img src=x onerror=alert(1)>'

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), unsafeText)
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    expect(await screen.findByText(unsafeText)).toBeInTheDocument()
    expect(document.querySelector('img')).not.toBeInTheDocument()
  })

  it('sends with Enter and keeps Shift+Enter available for multiline messages', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => parsedOutput)
    render(<CustomerChatPage api={api} />)
    const composer = screen.getByRole('textbox', { name: 'Your order' })

    await user.type(composer, '2 tea')
    await user.keyboard('{Shift>}{Enter}{/Shift}')
    expect(composer).toHaveValue('2 tea\n')
    expect(api.parseCustomerOrder).not.toHaveBeenCalled()

    await user.type(composer, 'and 1 coffee')
    await user.keyboard('{Enter}')
    await waitFor(() => expect(api.parseCustomerOrder).toHaveBeenCalledOnce())
    expect(api.parseCustomerOrder).toHaveBeenCalledWith('2 tea\nand 1 coffee')
  })

  it('shows an invalid backend response as an error instead of a success bubble', async () => {
    const user = userEvent.setup()
    const api = createApi(async () => {
      throw new OrderResponseValidationError()
    })
    render(<CustomerChatPage api={api} />)

    await user.type(screen.getByRole('textbox', { name: 'Your order' }), '2 kg chawal')
    await user.click(screen.getByRole('button', { name: 'Send order' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The parser response could not be verified.',
    )
    expect(screen.queryByRole('region', { name: 'Parsed order summary' })).not.toBeInTheDocument()
  })
})
