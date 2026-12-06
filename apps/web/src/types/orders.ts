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

export interface CustomerChatApi {
  parseCustomerOrder(orderText: string): Promise<OrderParseOutput>
}

export class OrderInputValidationError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'OrderInputValidationError'
  }
}

export class OrderResponseValidationError extends Error {
  constructor() {
    super('The order parser returned a response that could not be verified.')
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
