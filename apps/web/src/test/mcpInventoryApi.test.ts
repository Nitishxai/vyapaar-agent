import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js'
import { Server } from '@modelcontextprotocol/sdk/server/index.js'
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
  type CallToolResult,
} from '@modelcontextprotocol/sdk/types.js'
import { describe, expect, it, vi } from 'vitest'
import {
  fetchWithTimeout,
  InventoryApiError,
  MCP_REQUEST_TIMEOUT_MS,
  NitroStackInventoryApi,
} from '../lib/mcpInventoryApi'

const toolNames = [
  'create_product',
  'get_product',
  'list_products',
  'update_product',
  'delete_product',
  'get_low_stock_products',
  'get_server_info',
]

function createInMemoryMcpServer() {
  const server = new Server(
    { name: 'vyapaar-test', version: '0.1.0' },
    { capabilities: { tools: {} } },
  )
  const calls: Array<{ name: string; args: Record<string, unknown> }> = []
  let nextProductId = 43

  server.setRequestHandler(ListToolsRequestSchema, async () => ({
    tools: toolNames.map((name) => ({
      name,
      description: name,
      inputSchema: { type: 'object', properties: {} },
    })),
  }))

  server.setRequestHandler(CallToolRequestSchema, async ({ params }) => {
    const name = params.name
    const args = (params.arguments ?? {}) as Record<string, unknown>
    calls.push({ name, args })
    let response: unknown

    switch (name) {
      case 'create_product':
      case 'update_product':
        response = {
          product_id: Number(args.product_id ?? nextProductId++),
          name: String(args.name ?? 'Test product'),
          sku: String(args.sku ?? 'TEST-1'),
          unit_price: Number(args.unit_price ?? 10),
          stock_quantity: Number(args.stock_quantity ?? 1),
          low_stock_threshold: Number(args.low_stock_threshold ?? 2),
          is_low_stock: Number(args.stock_quantity ?? 1) <= Number(args.low_stock_threshold ?? 2),
          created_at: '2026-01-01T00:00:00+00:00',
          updated_at: '2026-01-01T00:00:00+00:00',
        }
        break
      case 'get_product':
        response = {
          product_id: Number(args.product_id),
          name: 'Test product',
          sku: 'TEST-1',
          unit_price: 10,
          stock_quantity: 1,
          low_stock_threshold: 2,
          is_low_stock: true,
          created_at: '2026-01-01T00:00:00+00:00',
          updated_at: '2026-01-01T00:00:00+00:00',
        }
        break
      case 'list_products':
      case 'get_low_stock_products':
        response = { products: [], count: 0 }
        break
      case 'delete_product':
        response = { deleted: true, product_id: Number(args.product_id) }
        break
      case 'get_server_info':
        response = {
          application: 'Vyapaar Agent',
          application_version: '0.1.0',
          python_version: '3.12',
          python_implementation: 'CPython',
          runtime: 'win32',
          nitrostack_version: '0.5.0',
          status: 'running',
        }
        break
      default:
        throw new Error(`Unexpected tool: ${name}`)
    }

    return {
      content: [{ type: 'text', text: JSON.stringify(response) }],
      structuredContent: response as Record<string, unknown>,
    }
  })

  return { server, calls }
}

async function connectedApi() {
  const { server, calls } = createInMemoryMcpServer()
  const createClient = async () => {
    const client = new Client({ name: 'test-client', version: '0.1.0' })
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair()
    await Promise.all([client.connect(clientTransport), server.connect(serverTransport)])
    return client
  }
  return { api: new NitroStackInventoryApi(createClient), calls }
}

async function connectedClient(): Promise<Client> {
  const { server } = createInMemoryMcpServer()
  const client = new Client({ name: 'test-client', version: '0.1.0' })
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair()
  await Promise.all([client.connect(clientTransport), server.connect(serverTransport)])
  return client
}

describe('NitroStack MCP inventory adapter', () => {
  it('discovers all seven existing tools and maps each UI action to its MCP tool', async () => {
    const { api, calls } = await connectedApi()
    expect(new Set(await api.listTools())).toEqual(new Set(toolNames))

    await api.listProducts()
    await api.getLowStockProducts()
    await api.getProduct(7)
    await api.createProduct({
      name: 'New product',
      sku: 'NEW-1',
      unit_price: 12.5,
      stock_quantity: 4,
      low_stock_threshold: 2,
    })
    await api.updateProduct({ product_id: 7, stock_quantity: 3 })
    await api.deleteProduct(7, 'DELETE')
    expect((await api.getServerInfo()).nitrostack_version).toBe('0.5.0')

    expect(calls.map((call) => call.name)).toEqual([
      'list_products',
      'get_low_stock_products',
      'get_product',
      'create_product',
      'update_product',
      'delete_product',
      'get_server_info',
    ])
    expect(calls.find((call) => call.name === 'delete_product')?.args).toEqual({
      product_id: 7,
      confirmation: 'DELETE',
    })
  })

  it('fails clearly when an expected inventory tool is missing', async () => {
    const server = new Server(
      { name: 'partial-server', version: '0.1.0' },
      { capabilities: { tools: {} } },
    )
    server.setRequestHandler(ListToolsRequestSchema, async () => ({
      tools: [{
        name: 'get_server_info',
        description: 'Server information',
        inputSchema: { type: 'object', properties: {} },
      }],
    }))

    let closeCalls = 0
    const createClient = async () => {
      const client = new Client({ name: 'test-client', version: '0.1.0' })
      const close = client.close.bind(client)
      client.close = async () => {
        closeCalls += 1
        await close()
      }
      const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair()
      await Promise.all([client.connect(clientTransport), server.connect(serverTransport)])
      return client
    }

    await expect(new NitroStackInventoryApi(createClient).listTools())
      .rejects.toThrow('missing required tools')
    expect(closeCalls).toBe(1)
  })

  it('rejects malformed product-list data returned by an MCP tool', async () => {
    const client = await connectedClient()
    const malformedResult: CallToolResult = {
      content: [{ type: 'text', text: '{"products":"invalid","count":0}' }],
      structuredContent: { products: 'invalid', count: 0 },
    }
    vi.spyOn(client, 'callTool').mockResolvedValueOnce(malformedResult)

    await expect(new NitroStackInventoryApi(async () => client).listProducts())
      .rejects.toMatchObject({ kind: 'protocol' })
  })

  it('rejects a delete response that does not confirm the requested deletion', async () => {
    const client = await connectedClient()
    const unconfirmedResult: CallToolResult = {
      content: [{ type: 'text', text: '{"deleted":false,"product_id":7}' }],
      structuredContent: { deleted: false, product_id: 7 },
    }
    vi.spyOn(client, 'callTool').mockResolvedValueOnce(unconfirmedResult)

    await expect(
      new NitroStackInventoryApi(async () => client).deleteProduct(7, 'DELETE'),
    ).rejects.toMatchObject({ kind: 'protocol' })
  })

  it('reconnects after an interrupted session and recovers when the server is available again', async () => {
    const clients: Client[] = []
    const createClient = async () => {
      const client = await connectedClient()
      clients.push(client)
      return client
    }
    const api = new NitroStackInventoryApi(createClient)

    await expect(api.listProducts()).resolves.toEqual({ products: [], count: 0 })
    vi.spyOn(clients[0], 'callTool').mockRejectedValueOnce(
      new TypeError('The MCP connection was interrupted.'),
    )

    await expect(api.listProducts()).resolves.toEqual({ products: [], count: 0 })
    expect(clients).toHaveLength(2)
  })

  it('uses bounded backoff and reports retry exhaustion when MCP stays unavailable', async () => {
    let attempts = 0
    const api = new NitroStackInventoryApi(async () => {
      attempts += 1
      throw new TypeError('Failed to fetch')
    })

    await expect(api.listProducts()).rejects.toMatchObject({
      kind: 'connection',
    } satisfies Partial<InventoryApiError>)
    expect(attempts).toBe(3)
  })

  it('does not automatically retry write calls after an uncertain connection failure', async () => {
    let attempts = 0
    const api = new NitroStackInventoryApi(async () => {
      attempts += 1
      throw new TypeError('Failed to fetch')
    })

    await expect(api.createProduct({
      name: 'Tea',
      sku: 'TEA-1',
      unit_price: 10,
      stock_quantity: 1,
      low_stock_threshold: 0,
    })).rejects.toMatchObject({ kind: 'connection' })
    expect(attempts).toBe(1)
  })

  it('aborts timed-out HTTP requests and reports a timeout', async () => {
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
      )
      const rejection = expect(request).rejects.toMatchObject({ name: 'TimeoutError' })
      await vi.advanceTimersByTimeAsync(MCP_REQUEST_TIMEOUT_MS)
      await rejection
      expect(requestSignal?.aborted).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })
})
