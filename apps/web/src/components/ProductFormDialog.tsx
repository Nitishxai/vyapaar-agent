import { useEffect, useRef, useState, type FormEvent } from 'react'
import { X } from 'lucide-react'
import { Modal } from './Modal'
import type { CanonicalUnit, Product, ProductInput } from '../types/inventory'

const CANONICAL_UNITS: CanonicalUnit[] = ['piece', 'kg', 'gram', 'litre', 'ml', 'pack', 'dozen']

interface ProductFormDialogProps {
  product?: Product
  saving: boolean
  error?: string
  onClose: () => void
  onRefresh: () => void
  onSubmit: (input: ProductInput) => Promise<void>
}

export function ProductFormDialog({
  product,
  saving,
  error = '',
  onClose,
  onRefresh,
  onSubmit,
}: ProductFormDialogProps) {
  const [name, setName] = useState(product?.name ?? '')
  const [sku, setSku] = useState(product?.sku ?? '')
  const [unitPrice, setUnitPrice] = useState(
    product ? String(product.unit_price) : '',
  )
  const [stockQuantity, setStockQuantity] = useState(
    product ? String(product.stock_quantity) : '',
  )
  const [threshold, setThreshold] = useState(
    product ? String(product.low_stock_threshold) : '0',
  )
  const [unit, setUnit] = useState<CanonicalUnit>(product?.unit ?? 'piece')
  const [category, setCategory] = useState(product?.category ?? 'general')
  const [aliasesText, setAliasesText] = useState((product?.aliases ?? []).join(', '))
  const [isActive, setIsActive] = useState<boolean>(product?.is_active ?? true)
  const [formError, setFormError] = useState('')
  const formErrorRef = useRef<HTMLParagraphElement>(null)

  useEffect(() => {
    if (formError) formErrorRef.current?.focus()
  }, [formError])

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!name.trim()) {
      setFormError('Product name cannot be blank.')
      return
    }
    const normalizedSku = sku.trim().toUpperCase()
    if (!/^[A-Z0-9][A-Z0-9._-]{0,63}$/.test(normalizedSku)) {
      setFormError('Enter a valid SKU using letters, numbers, dots, underscores, or hyphens.')
      return
    }
    if (!unitPrice.trim()) {
      setFormError('Enter a valid, non-negative price.')
      return
    }
    if (!stockQuantity.trim()) {
      setFormError('Stock quantity must be a non-negative whole number.')
      return
    }
    if (!threshold.trim()) {
      setFormError('Low-stock threshold must be a non-negative whole number.')
      return
    }

    const price = Number(unitPrice)
    const quantity = Number(stockQuantity)
    const lowStockThreshold = Number(threshold)

    if (!Number.isFinite(price) || price < 0) {
      setFormError('Enter a valid, non-negative price.')
      return
    }
    if (!/^(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$/.test(unitPrice.trim())) {
      setFormError('Use at most two decimal places for the unit price.')
      return
    }
    if (!Number.isInteger(quantity) || quantity < 0) {
      setFormError('Stock quantity must be a non-negative whole number.')
      return
    }
    if (!Number.isInteger(lowStockThreshold) || lowStockThreshold < 0) {
      setFormError('Low-stock threshold must be a non-negative whole number.')
      return
    }
    const parsedAliases: string[] = []
    const seenAliases = new Set<string>()
    for (const rawAlias of aliasesText.split(',')) {
      const cleaned = rawAlias.trim().replace(/\s+/g, ' ')
      if (!cleaned) continue
      if (cleaned.length > 100) {
        setFormError('Each alias must be 100 characters or fewer.')
        return
      }
      if (cleaned.includes('<') || cleaned.includes('>')) {
        setFormError('Aliases cannot contain HTML angle brackets (< or >).')
        return
      }
      const key = cleaned.toLocaleLowerCase()
      if (!seenAliases.has(key)) {
        seenAliases.add(key)
        parsedAliases.push(cleaned)
      }
    }
    if (parsedAliases.length > 50) {
      setFormError('You can add at most 50 aliases per product.')
      return
    }
    setFormError('')
    const normalizedCategory = category.trim().replace(/\s+/g, ' ')
    if (!normalizedCategory) {
      setFormError('Category cannot be blank.')
      return
    }
    if (normalizedCategory.length > 60) {
      setFormError('Category must be 60 characters or fewer.')
      return
    }
    if (normalizedCategory.includes('<') || normalizedCategory.includes('>')) {
      setFormError('Category cannot contain HTML angle brackets (< or >).')
      return
    }
    const initialUnit = product?.unit ?? 'piece'
    const initialCategory = product?.category ?? 'general'
    const initialAliases = product?.aliases ?? []
    const initialActive = product?.is_active ?? true
    const aliasesChanged =
      parsedAliases.length !== initialAliases.length ||
      parsedAliases.some((val, idx) => val !== initialAliases[idx])
    await onSubmit({
      name: name.trim(),
      sku: normalizedSku,
      unit_price: price,
      stock_quantity: quantity,
      low_stock_threshold: lowStockThreshold,
      ...(unit !== initialUnit ? { unit } : {}),
      ...(normalizedCategory !== initialCategory ? { category: normalizedCategory } : {}),
      ...(aliasesChanged ? { aliases: parsedAliases } : {}),
      ...(product && isActive !== initialActive ? { is_active: isActive } : {}),
    })
  }

  return (
    <Modal
      title={product ? 'Edit product' : 'Add product'}
      description={
        product
          ? 'Update the product details or adjust the quantity on hand.'
          : 'Add a product to your inventory catalogue.'
      }
      onClose={onClose}
      dismissible={!saving}
      className="dialog--form"
    >
      <button className="icon-button dialog-close" type="button" onClick={onClose} aria-label="Close form" disabled={saving}>
        <X aria-hidden="true" size={19} />
      </button>
      <form className="product-form" aria-busy={saving} onSubmit={(event) => void handleSubmit(event)}>
        <label>
          Product name
          <input
            autoComplete="off"
            name="name"
            required
            maxLength={200}
            disabled={saving}
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. Darjeeling tea · 250 g"
          />
        </label>
        <label>
          SKU
          <input
            autoComplete="off"
            name="sku"
            spellCheck={false}
            required
            minLength={1}
            maxLength={64}
            pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
            aria-describedby="sku-help"
            disabled={saving}
            value={sku}
            onChange={(event) => setSku(event.target.value.toUpperCase())}
            placeholder="e.g. TEA-250"
          />
          <span className="field-note" id="sku-help">Letters, numbers, dots, underscores, and hyphens.</span>
        </label>
        <label>
          Category
          <input
            autoComplete="off"
            name="category"
            maxLength={60}
            disabled={saving}
            value={category}
            onChange={(event) => setCategory(event.target.value)}
            placeholder="e.g. grains, beverages, general"
          />
        </label>
        <div className="form-grid">
          <label>
            Unit price (₹)
            <input
              inputMode="decimal"
              name="unit_price"
              type="number"
              min="0"
              step="0.01"
              required
              disabled={saving}
              value={unitPrice}
              onChange={(event) => setUnitPrice(event.target.value)}
              placeholder="0.00"
            />
          </label>
          <label>
            Stock quantity
            <input
              inputMode="numeric"
              name="stock_quantity"
              type="number"
              min="0"
              step="1"
              required
              disabled={saving}
              value={stockQuantity}
              onChange={(event) => setStockQuantity(event.target.value)}
              placeholder="0"
            />
          </label>
        </div>
        <label>
          Low-stock alert at
          <input
            inputMode="numeric"
            name="low_stock_threshold"
            type="number"
            min="0"
            step="1"
            required
            disabled={saving}
            value={threshold}
            onChange={(event) => setThreshold(event.target.value)}
            placeholder="0"
          />
          <span className="field-note">You’ll see an alert when stock reaches this quantity.</span>
        </label>
        <div className="form-grid">
          <label>
            Unit
            <select
              name="unit"
              disabled={saving}
              value={unit}
              onChange={(event) => setUnit(event.target.value as CanonicalUnit)}
            >
              {CANONICAL_UNITS.map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </label>
          <label>
            Aliases (comma-separated)
            <input
              autoComplete="off"
              name="aliases"
              disabled={saving}
              value={aliasesText}
              onChange={(event) => setAliasesText(event.target.value)}
              placeholder="e.g. chawal, चावल, rice"
            />
          </label>
        </div>
        {product && (
          <label className="checkbox-field" style={{ display: 'flex', flexDirection: 'row', alignItems: 'center', gap: '8px' }}>
            <input
              type="checkbox"
              name="is_active"
              disabled={saving}
              checked={isActive}
              onChange={(event) => setIsActive(event.target.checked)}
            />
            <span>Active (available for new customer orders)</span>
          </label>
        )}
        {formError && <p ref={formErrorRef} tabIndex={-1} className="form-error" role="alert">{formError}</p>}
        {error && (
          <>
            <p className="form-error" role="alert">{error}</p>
            <button className="button button--quiet" type="button" onClick={onRefresh}>
              Refresh inventory
            </button>
          </>
        )}
        <div className="dialog-actions">
          <button className="button button--quiet" type="button" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button className="button button--primary" type="submit" disabled={saving}>
            {saving ? 'Saving…' : product ? 'Save changes' : 'Add product'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
