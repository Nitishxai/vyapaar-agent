export const MAX_ORDER_TEXT_CHARACTERS = 4000

export type OrderUnit = 'kg' | 'g' | 'litre' | 'ml' | 'piece' | 'pack'

export interface ParsedOrderItem {
  product_name: string
  quantity: number
  product_evidence: string
  quantity_evidence: string
  unit: OrderUnit | null
  unit_evidence: string | null
}

export interface OrderParseOutput {
  status: 'parsed' | 'needs_clarification'
  items: ParsedOrderItem[]
  message: string
}

export type PersistedOrderStatus = 'draft' | 'confirmed' | 'paid' | 'cancelled'

export interface PersistedOrderItem {
  product_id: number
  product_name: string
  unit: OrderUnit | null
  quantity: number
  unit_price_paise: number
  line_total_paise: number
}

export interface PersistedOrder {
  order_id: number
  status: PersistedOrderStatus
  total_paise: number
  items: PersistedOrderItem[]
  created_at: string
  updated_at: string
}

export interface UnresolvedOrderItem {
  product_name: string
  reason: 'unknown' | 'ambiguous'
}

export interface OrderDraftResult {
  status: 'draft' | 'needs_clarification'
  order: PersistedOrder | null
  unresolved_items: UnresolvedOrderItem[]
  message: string
  replayed: boolean
}

export interface OrderActionResult {
  order: PersistedOrder
  replayed: boolean
}

export interface CustomerChatApi {
  parseCustomerOrder(orderText: string): Promise<OrderParseOutput>
  createOrderDraft(
    orderText: string,
    idempotencyKey: string,
  ): Promise<OrderDraftResult>
  confirmOrder(orderId: number, idempotencyKey: string): Promise<OrderActionResult>
  releaseOrderReservation(
    orderId: number,
    idempotencyKey: string,
  ): Promise<OrderActionResult>
}

export class OrderInputValidationError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'OrderInputValidationError'
  }
}

export class OrderResponseValidationError extends Error {
  constructor() {
    super('The order service returned a response that could not be verified.')
    this.name = 'OrderResponseValidationError'
  }
}

const UNIT_EVIDENCE_FORMS = new Map<string, OrderUnit>([
  ['kg', 'kg'],
  ['g', 'g'],
  ['litre', 'litre'],
  ['litres', 'litre'],
  ['ml', 'ml'],
  ['piece', 'piece'],
  ['pieces', 'piece'],
  ['pack', 'pack'],
  ['packs', 'pack'],
])
const OUTPUT_KEYS = ['status', 'items', 'message']
const ITEM_KEYS = [
  'product_name',
  'quantity',
  'product_evidence',
  'quantity_evidence',
  'unit',
  'unit_evidence',
]

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasExactKeys(value: Record<string, unknown>, expected: string[]): boolean {
  const keys = Object.keys(value)
  return keys.length === expected.length
    && expected.every((key) => Object.prototype.hasOwnProperty.call(value, key))
}

function isBoundedText(value: unknown, maximum: number): value is string {
  return typeof value === 'string'
    && value.trim().length > 0
    && Array.from(value).length <= maximum
}

function isOrderUnit(value: unknown): value is OrderUnit {
  return typeof value === 'string'
    && (value === 'kg'
      || value === 'g'
      || value === 'litre'
      || value === 'ml'
      || value === 'piece'
      || value === 'pack')
}

function containsUnsupportedControlCharacter(value: string): boolean {
  for (const character of value) {
    const codePoint = character.codePointAt(0)
    if (
      codePoint !== undefined
      && ((codePoint >= 0 && codePoint <= 8)
        || codePoint === 11
        || codePoint === 12
        || (codePoint >= 14 && codePoint <= 31)
        || codePoint === 127)
    ) {
      return true
    }
  }
  return false
}

export function validateOrderText(value: unknown): string {
  if (typeof value !== 'string') {
    throw new OrderInputValidationError('Enter your order as text.')
  }

  const normalized = value.trim()
  const characterCount = Array.from(normalized).length
  if (characterCount < 3 || characterCount > MAX_ORDER_TEXT_CHARACTERS) {
    throw new OrderInputValidationError('Enter an order between 3 and 4,000 characters.')
  }
  if (containsUnsupportedControlCharacter(normalized)) {
    throw new OrderInputValidationError('Remove unsupported control characters from the order.')
  }

  return normalized
}

export function validateOrderParseOutput(value: unknown): OrderParseOutput {
  if (
    !isRecord(value)
    || !hasExactKeys(value, OUTPUT_KEYS)
    || (value.status !== 'parsed' && value.status !== 'needs_clarification')
    || !Array.isArray(value.items)
    || value.items.length > 100
    || !isBoundedText(value.message, 200)
  ) {
    throw new OrderResponseValidationError()
  }

  if (
    (value.status === 'parsed' && value.items.length === 0)
    || (value.status === 'needs_clarification' && value.items.length !== 0)
  ) {
    throw new OrderResponseValidationError()
  }

  const items: ParsedOrderItem[] = value.items.map((item) => {
    if (
      !isRecord(item)
      || !hasExactKeys(item, ITEM_KEYS)
      || !isBoundedText(item.product_name, 200)
      || typeof item.quantity !== 'number'
      || !Number.isSafeInteger(item.quantity)
      || item.quantity <= 0
      || !isBoundedText(item.product_evidence, 200)
      || !isBoundedText(item.quantity_evidence, 40)
    ) {
      throw new OrderResponseValidationError()
    }

    const unit = item.unit
    const unitEvidence = item.unit_evidence
    if (
      (unit !== null && !isOrderUnit(unit))
      || (unitEvidence !== null && !isBoundedText(unitEvidence, 32))
      || ((unit === null) !== (unitEvidence === null))
    ) {
      throw new OrderResponseValidationError()
    }

    if (
      unit !== null
      && unitEvidence !== null
      && UNIT_EVIDENCE_FORMS.get(unitEvidence.trim().toLowerCase()) !== unit
    ) {
      throw new OrderResponseValidationError()
    }

    return {
      product_name: item.product_name,
      quantity: item.quantity,
      product_evidence: item.product_evidence,
      quantity_evidence: item.quantity_evidence,
      unit,
      unit_evidence: unitEvidence,
    }
  })

  return {
    status: value.status,
    items,
    message: value.message,
  }
}

const ORDER_STATUS_VALUES: PersistedOrderStatus[] = [
  'draft',
  'confirmed',
  'paid',
  'cancelled',
]
const ORDER_DRAFT_KEYS = [
  'status',
  'order',
  'unresolved_items',
  'message',
  'replayed',
]
const ORDER_ACTION_KEYS = ['order', 'replayed']
const ORDER_KEYS = [
  'order_id',
  'status',
  'total_paise',
  'items',
  'created_at',
  'updated_at',
]
const ORDER_ITEM_KEYS = [
  'product_id',
  'product_name',
  'unit',
  'quantity',
  'unit_price_paise',
  'line_total_paise',
]

function isNonNegativeSafeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function validatePersistedOrder(value: unknown): PersistedOrder {
  if (
    !isRecord(value)
    || !hasExactKeys(value, ORDER_KEYS)
    || !isNonNegativeSafeInteger(value.order_id)
    || value.order_id === 0
    || typeof value.status !== 'string'
    || !ORDER_STATUS_VALUES.includes(value.status as PersistedOrderStatus)
    || !isNonNegativeSafeInteger(value.total_paise)
    || !Array.isArray(value.items)
    || value.items.length === 0
    || value.items.length > 100
    || typeof value.created_at !== 'string'
    || !Number.isFinite(Date.parse(value.created_at))
    || typeof value.updated_at !== 'string'
    || !Number.isFinite(Date.parse(value.updated_at))
  ) {
    throw new OrderResponseValidationError()
  }

  let total = 0
  const items = value.items.map((item): PersistedOrderItem => {
    if (
      !isRecord(item)
      || !hasExactKeys(item, ORDER_ITEM_KEYS)
      || !isNonNegativeSafeInteger(item.product_id)
      || item.product_id === 0
      || !isBoundedText(item.product_name, 200)
      || (item.unit !== null && !isOrderUnit(item.unit))
      || !isNonNegativeSafeInteger(item.quantity)
      || item.quantity === 0
      || !isNonNegativeSafeInteger(item.unit_price_paise)
      || !isNonNegativeSafeInteger(item.line_total_paise)
      || item.line_total_paise !== item.quantity * item.unit_price_paise
    ) {
      throw new OrderResponseValidationError()
    }

    total += item.line_total_paise
    if (!Number.isSafeInteger(total)) throw new OrderResponseValidationError()
    return {
      product_id: item.product_id,
      product_name: item.product_name,
      unit: item.unit,
      quantity: item.quantity,
      unit_price_paise: item.unit_price_paise,
      line_total_paise: item.line_total_paise,
    }
  })

  if (total !== value.total_paise) throw new OrderResponseValidationError()
  return {
    order_id: value.order_id,
    status: value.status as PersistedOrderStatus,
    total_paise: value.total_paise,
    items,
    created_at: value.created_at,
    updated_at: value.updated_at,
  }
}

export function validateOrderDraftResult(value: unknown): OrderDraftResult {
  if (
    !isRecord(value)
    || !hasExactKeys(value, ORDER_DRAFT_KEYS)
    || (value.status !== 'draft' && value.status !== 'needs_clarification')
    || !Array.isArray(value.unresolved_items)
    || value.unresolved_items.length > 100
    || !isBoundedText(value.message, 500)
    || typeof value.replayed !== 'boolean'
  ) {
    throw new OrderResponseValidationError()
  }

  const unresolvedItems = value.unresolved_items.map((item): UnresolvedOrderItem => {
    if (
      !isRecord(item)
      || !hasExactKeys(item, ['product_name', 'reason'])
      || !isBoundedText(item.product_name, 200)
      || (item.reason !== 'unknown' && item.reason !== 'ambiguous')
    ) {
      throw new OrderResponseValidationError()
    }
    return { product_name: item.product_name, reason: item.reason }
  })

  if (value.status === 'draft') {
    const order = validatePersistedOrder(value.order)
    if (order.status !== 'draft' || unresolvedItems.length !== 0) {
      throw new OrderResponseValidationError()
    }
    return {
      status: 'draft',
      order,
      unresolved_items: [],
      message: value.message,
      replayed: value.replayed,
    }
  }

  if (value.order !== null) throw new OrderResponseValidationError()
  return {
    status: 'needs_clarification',
    order: null,
    unresolved_items: unresolvedItems,
    message: value.message,
    replayed: value.replayed,
  }
}

export function validateOrderActionResult(value: unknown): OrderActionResult {
  if (
    !isRecord(value)
    || !hasExactKeys(value, ORDER_ACTION_KEYS)
    || typeof value.replayed !== 'boolean'
  ) {
    throw new OrderResponseValidationError()
  }
  return {
    order: validatePersistedOrder(value.order),
    replayed: value.replayed,
  }
}
