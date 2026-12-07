import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { readCsrfCookie } from './authApi'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'
import type { CallToolResult } from '@modelcontextprotocol/sdk/types.js'
import type {
  CanonicalUnit,
  InventoryApi,
  Product,
  ProductChanges,
  ProductInput,
  ProductList,
  ServerInfo,
} from '../types/inventory'
import {
  OrderInputValidationError,
  OrderResponseValidationError,
  validateOrderActionResult,
  validateOrderDraftResult,
  validateOrderParseOutput,
  validateOrderText,
} from '../types/orders'
import type {
  CustomerChatApi,
  OrderActionResult,
  OrderDraftResult,
  OrderParseOutput,
} from '../types/orders'

const REQUIRED_TOOLS = [
  'create_product',
  'get_product',
  'list_products',
  'update_product',
  'delete_product',
  'get_low_stock_products',
  'get_server_info',
  'create_order_draft',
  'get_order',
  'confirm_order',
  'release_order_reservation',
  'create_simulated_upi_payment',
  'mark_payment_paid',
  'mark_payment_failed',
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
      fetch: (input, init) => {
        const csrf = readCsrfCookie()
        const headers = new Headers(init?.headers)
        if (csrf && !headers.has('X-CSRF-Token')) {
          headers.set('X-CSRF-Token', csrf)
        }
        return fetchWithTimeout(
          input,
          { ...init, headers, credentials: 'same-origin' },
          globalThis.fetch,
          requestTimeoutMs,
        )
      },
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

function readToolResult(result: CallToolResult): unknown {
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

  if (result.structuredContent !== undefined) {
    return result.structuredContent
  }

  const text = result.content.find((item) => item.type === 'text')?.text
  if (!text) {
    throw new InventoryApiError('The inventory server returned an empty response.', 'protocol')
  }

  try {
    return JSON.parse(text) as unknown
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

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isNonNegativeSafeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function invalidInventoryResponse(): never {
  throw new InventoryApiError(
    'The inventory server returned an invalid response. Refresh inventory to verify whether the operation completed.',
    'protocol',
  )
}

const CANONICAL_UNITS = new Set<CanonicalUnit>([
  'kg',
  'gram',
  'litre',
  'ml',
  'piece',
  'pack',
  'dozen',
])

function parseProduct(value: unknown): Product {
  if (!isRecord(value)) return invalidInventoryResponse()

  const {
    product_id,
    name,
    sku,
    unit_price,
    unit,
    category,
    aliases,
    stock_quantity,
    low_stock_threshold,
    is_low_stock,
    is_active,
    created_at,
    updated_at,
  } = value
  if (
    !isNonNegativeSafeInteger(product_id)
    || product_id === 0
    || typeof name !== 'string'
    || !name.trim()
    || typeof sku !== 'string'
    || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(sku)
    || typeof unit_price !== 'number'
    || !Number.isFinite(unit_price)
    || unit_price < 0
    || (unit !== undefined && (typeof unit !== 'string' || !CANONICAL_UNITS.has(unit as CanonicalUnit)))
    || (category !== undefined && (typeof category !== 'string' || !category.trim()))
    || (aliases !== undefined && (!Array.isArray(aliases) || aliases.some((a) => typeof a !== 'string')))
    || !isNonNegativeSafeInteger(stock_quantity)
    || !isNonNegativeSafeInteger(low_stock_threshold)
    || typeof is_low_stock !== 'boolean'
    || is_low_stock !== (stock_quantity <= low_stock_threshold)
    || (is_active !== undefined && typeof is_active !== 'boolean')
    || typeof created_at !== 'string'
    || !Number.isFinite(Date.parse(created_at))
    || typeof updated_at !== 'string'
    || !Number.isFinite(Date.parse(updated_at))
  ) {
    return invalidInventoryResponse()
  }

  return {
    product_id,
    name,
    sku,
    unit_price,
    unit: (unit as CanonicalUnit | undefined) ?? 'piece',
    category: category ?? 'general',
    aliases: aliases ?? [],
    stock_quantity,
    low_stock_threshold,
    is_low_stock,
    is_active: is_active ?? true,
    created_at,
    updated_at,
  }
}

function parseProductList(value: unknown): ProductList {
  if (
    !isRecord(value)
    || !Array.isArray(value.products)
    || !isNonNegativeSafeInteger(value.count)
  ) {
    return invalidInventoryResponse()
  }

  const products = value.products.map(parseProduct)
  if (
    products.length !== value.count
    || new Set(products.map((product) => product.product_id)).size !== products.length
  ) {
    return invalidInventoryResponse()
  }

  return { products, count: value.count }
}

function requireServerInfoString(
  value: Record<string, unknown>,
  field: keyof ServerInfo,
): string {
  const fieldValue = value[field]
  if (typeof fieldValue !== 'string' || !fieldValue.trim()) {
    return invalidInventoryResponse()
  }
  return fieldValue
}

function parseServerInfo(value: unknown): ServerInfo {
  if (!isRecord(value)) return invalidInventoryResponse()
  return {
    application: requireServerInfoString(value, 'application'),
    application_version: requireServerInfoString(value, 'application_version'),
    python_version: requireServerInfoString(value, 'python_version'),
    python_implementation: requireServerInfoString(value, 'python_implementation'),
    runtime: requireServerInfoString(value, 'runtime'),
    nitrostack_version: requireServerInfoString(value, 'nitrostack_version'),
    status: requireServerInfoString(value, 'status'),
  }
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

  private async call(
    name: string,
    args: Record<string, unknown>,
    retryable = false,
    timeoutMs = this.timeoutMs,
  ): Promise<unknown> {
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
        return readToolResult(result)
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

  async listProducts(): Promise<ProductList> {
    return parseProductList(await this.call('list_products', {}, true))
  }

  async getLowStockProducts(): Promise<ProductList> {
    return parseProductList(await this.call('get_low_stock_products', {}, true))
  }

  async getProduct(productId: number): Promise<Product> {
    const product = parseProduct(
      await this.call('get_product', { product_id: productId }, true),
    )
    if (product.product_id !== productId) return invalidInventoryResponse()
    return product
  }

  async createProduct(input: ProductInput): Promise<Product> {
    return parseProduct(await this.call('create_product', { ...input }))
  }

  async updateProduct(input: ProductChanges): Promise<Product> {
    const product = parseProduct(await this.call('update_product', { ...input }))
    if (product.product_id !== input.product_id) return invalidInventoryResponse()
    return product
  }

  async deleteProduct(productId: number, confirmation: 'DELETE'): Promise<void> {
    const result = await this.call('delete_product', {
      product_id: productId,
      confirmation,
    })
    if (
      !isRecord(result)
      || result.deleted !== true
      || result.product_id !== productId
    ) {
      invalidInventoryResponse()
    }
  }

  async searchItems(query: string, includeInactive = false): Promise<ProductList> {
    return parseProductList(
      await this.call('search_item', { query, include_inactive: includeInactive }, true),
    )
  }

  async getServerInfo(): Promise<ServerInfo> {
    return parseServerInfo(await this.call('get_server_info', {}, true))
  }

  async parseCustomerOrder(orderText: string): Promise<OrderParseOutput> {
    const normalizedText = validateOrderText(orderText)
    const result = await this.call(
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

  async createOrderDraft(
    orderText: string,
    idempotencyKey: string,
  ): Promise<OrderDraftResult> {
    const normalizedText = validateOrderText(orderText)
    if (!isUuid(idempotencyKey)) {
      throw new OrderInputValidationError('A valid order request key is required.')
    }
    const result = await this.call(
      'create_order_draft',
      { order_text: normalizedText, idempotency_key: idempotencyKey },
      false,
      ORDER_PARSE_TIMEOUT_MS,
    )
    try {
      return validateOrderDraftResult(result)
    } catch (error) {
      if (error instanceof OrderResponseValidationError) {
        throw new InventoryApiError(error.message, 'protocol')
      }
      throw error
    }
  }

  async confirmOrder(
    orderId: number,
    idempotencyKey: string,
  ): Promise<OrderActionResult> {
    return this.callOrderAction(
      'confirm_order',
      { order_id: orderId, confirmation: 'CONFIRM', idempotency_key: idempotencyKey },
    )
  }

  async releaseOrderReservation(
    orderId: number,
    idempotencyKey: string,
  ): Promise<OrderActionResult> {
    return this.callOrderAction(
      'release_order_reservation',
      { order_id: orderId, confirmation: 'RELEASE', idempotency_key: idempotencyKey },
    )
  }

  private async callOrderAction(
    name: 'confirm_order' | 'release_order_reservation',
    args: Record<string, unknown>,
  ): Promise<OrderActionResult> {
    if (
      typeof args.order_id !== 'number'
      || !Number.isSafeInteger(args.order_id)
      || args.order_id <= 0
      || typeof args.idempotency_key !== 'string'
      || !isUuid(args.idempotency_key)
    ) {
      throw new OrderInputValidationError('A valid order ID and request key are required.')
    }
    const result = await this.call(name, args)
    try {
      const validated = validateOrderActionResult(result)
      if (validated.order.order_id !== args.order_id) {
        throw new OrderResponseValidationError()
      }
      return validated
    } catch (error) {
      if (error instanceof OrderResponseValidationError) {
        throw new InventoryApiError(error.message, 'protocol')
      }
      throw error
    }
  }
}

function isUuid(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
    .test(value)
}

export const inventoryApi = new NitroStackInventoryApi()
export const customerChatApi = new NitroStackInventoryApi(undefined, ORDER_PARSE_TIMEOUT_MS)
