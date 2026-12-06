import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js'
import { Server } from '@modelcontextprotocol/sdk/server/index.js'
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from '@modelcontextprotocol/sdk/types.js'
import { describe, expect, it, vi } from 'vitest'
import {
  fetchWithTimeout,
  InventoryApiError,
  MCP_REQUEST_TIMEOUT_MS,
  NitroStackInventoryApi,
  ORDER_PARSE_TIMEOUT_MS,
} from '../lib/mcpInventoryApi'
import {
  OrderInputValidationError,
  type OrderParseOutput,
} from '../types/orders'

const inventoryToolNames = [
  'create_product',
  'get_product',
  'list_products',
  'update_product',
  'delete_product',
  'get_low_stock_products',
  'get_server_info',
]

const orderToolNames = [
  'create_order_draft',
  'get_order',
  'confirm_order',
  'release_order_reservation',
  'create_simulated_upi_payment',
  'mark_payment_paid',
  'mark_payment_failed',
]

const parsedResponse: OrderParseOutput = {
  status: 'parsed',
  items: [{
    product_name: 'chawal',
    quantity: 2,
    product_evidence: 'chawal',
    quantity_evidence: '2',
    unit: 'kg',
    unit_evidence: 'kg',
  }],
  message: 'Order details were extracted from the provided text; verify before use.',
}

function createInMemoryApi(response: Record<string, unknown>, isError = false) {
  const calls: Array<{ name: string; args: Record<string, unknown> }> = []
  const server = new Server(
    { name: 'vyapaar-chat-test', version: '0.1.0' },
    { capabilities: { tools: {} } },
  )
  server.setRequestHandler(ListToolsRequestSchema, async () => ({
    tools: [...inventoryToolNames, ...orderToolNames, 'parse_customer_order'].map((name) => ({
      name,
      description: name,
      inputSchema: { type: 'object', properties: {} },
    })),
  }))
  server.setRequestHandler(CallToolRequestSchema, async ({ params }) => {
    calls.push({
      name: params.name,
      args: (params.arguments ?? {}) as Record<string, unknown>,
    })
    return {
      content: [{ type: 'text', text: JSON.stringify(response) }],
      isError,
      structuredContent: response,
    }
  })

  const createClient = async () => {
    const client = new Client({ name: 'vyapaar-chat-test-client', version: '0.1.0' })
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair()
    await Promise.all([
      client.connect(clientTransport),
      server.connect(serverTransport),
    ])
    return client
  }

  return {
    api: new NitroStackInventoryApi(createClient, ORDER_PARSE_TIMEOUT_MS),
    calls,
  }
}

describe('NitroStack MCP customer chat adapter', () => {
  it('calls the read-only parser with the submitted text and validates its evidence', async () => {
    const { api, calls } = createInMemoryApi({ ...parsedResponse })
    const orderText = '2 kg chawal aur 1 Maggi'

    await expect(api.parseCustomerOrder(orderText)).resolves.toEqual(parsedResponse)
    expect(calls).toEqual([{
      name: 'parse_customer_order',
      args: { order_text: orderText },
    }])
  })

  it('rejects invalid input before making an MCP request', async () => {
    const { api, calls } = createInMemoryApi({ ...parsedResponse })

    await expect(api.parseCustomerOrder('  ')).rejects.toBeInstanceOf(
      OrderInputValidationError,
    )
    expect(calls).toHaveLength(0)
  })

  it('rejects unsupported units and inconsistent clarification responses', async () => {
    const unsupportedUnit = {
      ...parsedResponse,
      items: [{
        ...parsedResponse.items[0],
        unit: 'dozen',
        unit_evidence: 'dozen',
      }],
    }
    const unsupportedApi = createInMemoryApi(unsupportedUnit)
    await expect(unsupportedApi.api.parseCustomerOrder('2 kg chawal'))
      .rejects.toMatchObject({ kind: 'protocol' } satisfies Partial<InventoryApiError>)

    const partialClarification = createInMemoryApi({
      status: 'needs_clarification',
      items: parsedResponse.items,
      message: 'Please clarify the order.',
    })
    await expect(partialClarification.api.parseCustomerOrder('2 kg chawal'))
      .rejects.toBeInstanceOf(InventoryApiError)
  })

  it('does not automatically repeat an unavailable parser request', async () => {
    const { api, calls } = createInMemoryApi(
      { error: 'Local Ollama is unavailable.' },
      true,
    )

    await expect(api.parseCustomerOrder('2 kg chawal'))
      .rejects.toMatchObject({ kind: 'server' } satisfies Partial<InventoryApiError>)
    expect(calls).toHaveLength(1)
  })

  it('supports the longer bounded timeout required by local model parsing', async () => {
    vi.useFakeTimers()
    let requestSignal: AbortSignal | null | undefined
    const slowFetch = async (
      _input: RequestInfo | URL,
      init?: RequestInit,
    ): Promise<Response> => new Promise((_resolve, reject) => {
      requestSignal = init?.signal
      requestSignal?.addEventListener(
        'abort',
        () => reject(new DOMException('Aborted', 'AbortError')),
        { once: true },
      )
    })

    try {
      const request = fetchWithTimeout(
        'http://127.0.0.1:3000/mcp',
        { method: 'POST' },
        slowFetch,
        ORDER_PARSE_TIMEOUT_MS,
      )
      const rejection = expect(request).rejects.toMatchObject({ name: 'TimeoutError' })
      await vi.advanceTimersByTimeAsync(MCP_REQUEST_TIMEOUT_MS)
      expect(requestSignal?.aborted).toBe(false)
      await vi.advanceTimersByTimeAsync(ORDER_PARSE_TIMEOUT_MS - MCP_REQUEST_TIMEOUT_MS)
      await rejection
      expect(requestSignal?.aborted).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })

  it('rejects a malformed parser response rather than returning a success-shaped value', async () => {
    const { api } = createInMemoryApi({
      status: 'parsed',
      items: [],
      message: 'The model returned no items.',
    })

    await expect(api.parseCustomerOrder('2 kg chawal'))
      .rejects.toBeInstanceOf(InventoryApiError)
  })
})
