import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'
import type { CallToolResult } from '@modelcontextprotocol/sdk/types.js'
import type {
  InventoryApi,
  Product,
  ProductChanges,
  ProductInput,
  ProductList,
  ServerInfo,
} from '../types/inventory'
import {
  OrderResponseValidationError,
  validateOrderParseOutput,
  validateOrderText,
} from '../types/orders'
import type { CustomerChatApi, OrderParseOutput } from '../types/orders'

const REQUIRED_TOOLS = [
  'create_product',
  'get_product',
  'list_products',
  'update_product',
  'delete_product',
  'get_low_stock_products',
  'get_server_info',
] as const

export const MCP_REQUEST_TIMEOUT_MS = 8_000
export const ORDER_PARSE_TIMEOUT_MS = 55_000
const MAX_READ_ATTEMPTS = 3
const INITIAL_RETRY_DELAY_MS = 250

type ToolClient = Pick<Client, 'listTools' | 'callTool' | 'close'>
type ToolClientFactory = (requestTimeoutMs: number) => Promise<ToolClient>

export type InventoryApiErrorKind = 'connection' | 'timeout' | 'server' | 'protocol'

export class InventoryApiError extends Error {
  readonly kind: InventoryApiErrorKind

  constructor(
    message: string,
    kind: InventoryApiErrorKind,
  ) {
    super(message)
    this.kind = kind
    this.name = 'InventoryApiError'
  }
}

export async function fetchWithTimeout(
  input: RequestInfo | URL,
  init?: RequestInit,
  fetchImpl: typeof fetch = globalThis.fetch,
  timeoutMs = MCP_REQUEST_TIMEOUT_MS,
): Promise<Response> {
  const method = init?.method
    ?? (typeof Request !== 'undefined' && input instanceof Request ? input.method : 'POST')
  if (method.toUpperCase() === 'GET') return fetchImpl(input, init)

  const controller = new AbortController()
  const upstreamSignal = init?.signal
  let timedOut = false
  const abortFromUpstream = () => controller.abort(upstreamSignal?.reason)
  if (upstreamSignal?.aborted) abortFromUpstream()
  else upstreamSignal?.addEventListener('abort', abortFromUpstream, { once: true })

  const timeoutId = globalThis.setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)

  try {
    return await fetchImpl(input, { ...init, signal: controller.signal })
  } catch (error) {
    if (timedOut) {
      const timeoutError = new Error(`MCP request timed out after ${timeoutMs} ms.`)
      timeoutError.name = 'TimeoutError'
      throw timeoutError
    }
    throw error
  } finally {
    globalThis.clearTimeout(timeoutId)
    upstreamSignal?.removeEventListener('abort', abortFromUpstream)
  }
}

function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : 'The MCP request failed.'
}

function normalizeTransportError(error: unknown): InventoryApiError {
  if (error instanceof InventoryApiError) return error
  const message = messageFrom(error)
  const kind = error instanceof Error
    && (error.name === 'TimeoutError' || /timed?\s*out|timeout/i.test(message))
    ? 'timeout'
    : 'connection'
  return new InventoryApiError(message, kind)
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => globalThis.setTimeout(resolve, milliseconds))
}

function createBrowserClient(requestTimeoutMs = MCP_REQUEST_TIMEOUT_MS): Promise<ToolClient> {
  const client = new Client({ name: 'vyapaar-inventory-web', version: '0.1.0' })
  const transport = new StreamableHTTPClientTransport(
    new URL('/mcp', window.location.origin),
    {
      fetch: (input, init) => fetchWithTimeout(
        input,
        init,
        globalThis.fetch,
        requestTimeoutMs,
      ),
      reconnectionOptions: {
        initialReconnectionDelay: INITIAL_RETRY_DELAY_MS,
        maxReconnectionDelay: 1_000,
        reconnectionDelayGrowFactor: 2,
        maxRetries: MAX_READ_ATTEMPTS - 1,
      },
    },
  )
  return client.connect(transport, { timeout: requestTimeoutMs }).then(() => client)
}

function readToolResult<T>(result: CallToolResult): T {
  if (result.isError) {
    const message = result.content
      .filter((item) => item.type === 'text')
      .map((item) => item.text)
      .join('\n')
    throw new InventoryApiError(
      message || 'The inventory server rejected the request.',
      'server',
    )
  }

  if (result.structuredContent) {
    return result.structuredContent as T
  }

  const text = result.content.find((item) => item.type === 'text')?.text
  if (!text) {
    throw new InventoryApiError('The inventory server returned an empty response.', 'protocol')
  }

  try {
    return JSON.parse(text) as T
  } catch {
    throw new InventoryApiError('The inventory server returned an invalid response.', 'protocol')
  }
}

function isCallToolResult(result: unknown): result is CallToolResult {
  return (
    typeof result === 'object' &&
    result !== null &&
    'content' in result &&
    Array.isArray(result.content)
  )
}

export class NitroStackInventoryApi implements InventoryApi, CustomerChatApi {
  private client?: ToolClient
  private connecting?: Promise<ToolClient>
  private readonly createClient: ToolClientFactory
  private readonly timeoutMs: number

  constructor(
    createClient: ToolClientFactory = createBrowserClient,
    timeoutMs = MCP_REQUEST_TIMEOUT_MS,
  ) {
    this.createClient = createClient
    this.timeoutMs = timeoutMs
  }

  private async getClient(): Promise<ToolClient> {
    if (this.client) return this.client

    let candidate: ToolClient | undefined
    this.connecting ??= Promise.resolve()
      .then(() => this.createClient(this.timeoutMs))
      .then(async (client) => {
        candidate = client
        const { tools } = await client.listTools(undefined, {
          timeout: this.timeoutMs,
        })
        const availableTools = new Set(tools.map((tool) => tool.name))
        const missingTools = REQUIRED_TOOLS.filter((name) => !availableTools.has(name))

        if (missingTools.length > 0) {
          throw new InventoryApiError(
            `The MCP server is missing required tools: ${missingTools.join(', ')}.`,
            'protocol',
          )
        }

        this.client = client
        return client
      })
      .catch(async (error: unknown) => {
        if (candidate) {
          try {
            await candidate.close()
          } catch (closeError) {
            throw new InventoryApiError(
              `${messageFrom(error)} The incomplete MCP connection could not be closed: ${messageFrom(closeError)}`,
              'connection',
            )
          }
        }
        throw error
      })
      .finally(() => {
        this.connecting = undefined
      })

    return this.connecting
  }

  async listTools(): Promise<string[]> {
    const { tools } = await (await this.getClient()).listTools(undefined, {
      timeout: this.timeoutMs,
    })
    return tools.map((tool) => tool.name)
  }

  private async call<T>(
    name: string,
    args: Record<string, unknown>,
    retryable = false,
    timeoutMs = this.timeoutMs,
  ): Promise<T> {
    const attempts = retryable ? MAX_READ_ATTEMPTS : 1

    for (let attempt = 0; attempt < attempts; attempt += 1) {
      let client: ToolClient | undefined
      try {
        client = await this.getClient()
        const result = await client.callTool(
          { name, arguments: args },
          undefined,
          { timeout: timeoutMs },
        )
        if (!isCallToolResult(result)) {
          throw new InventoryApiError(
            'The MCP server returned a task instead of a completed tool result.',
            'protocol',
          )
        }
        return readToolResult<T>(result)
      } catch (error) {
        if (
          error instanceof InventoryApiError
          && error.kind !== 'connection'
          && error.kind !== 'timeout'
        ) {
          throw error
        }

        const failure = normalizeTransportError(error)
        if (client) {
          try {
            if (this.client === client) this.client = undefined
            await client.close()
          } catch (closeError) {
            throw new InventoryApiError(
              `${failure.message} The failed MCP connection could not be closed: ${messageFrom(closeError)}`,
              'connection',
            )
          }
        }

        if (attempt + 1 >= attempts) throw failure
        await delay(INITIAL_RETRY_DELAY_MS * (2 ** attempt))
      }
    }

    throw new InventoryApiError('The MCP request exhausted its retry limit.', 'connection')
  }

  listProducts(): Promise<ProductList> {
    return this.call<ProductList>('list_products', {}, true)
  }

  getLowStockProducts(): Promise<ProductList> {
    return this.call<ProductList>('get_low_stock_products', {}, true)
  }

  getProduct(productId: number): Promise<Product> {
    return this.call<Product>('get_product', { product_id: productId }, true)
  }

  createProduct(input: ProductInput): Promise<Product> {
    return this.call<Product>('create_product', { ...input })
  }

  updateProduct(input: ProductChanges): Promise<Product> {
    return this.call<Product>('update_product', { ...input })
  }

  async deleteProduct(productId: number, confirmation: 'DELETE'): Promise<void> {
    await this.call<{ deleted: boolean; product_id: number }>('delete_product', {
      product_id: productId,
      confirmation,
    })
  }

  getServerInfo(): Promise<ServerInfo> {
    return this.call<ServerInfo>('get_server_info', {}, true)
  }

  async parseCustomerOrder(orderText: string): Promise<OrderParseOutput> {
    const normalizedText = validateOrderText(orderText)
    const result = await this.call<unknown>(
      'parse_customer_order',
      { order_text: normalizedText },
    )
    try {
      return validateOrderParseOutput(result)
    } catch (error) {
      if (error instanceof OrderResponseValidationError) {
        throw new InventoryApiError(error.message, 'protocol')
      }
      throw error
    }
  }
}

export const inventoryApi = new NitroStackInventoryApi()
export const customerChatApi = new NitroStackInventoryApi(undefined, ORDER_PARSE_TIMEOUT_MS)
