import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Search, ChevronDown } from 'lucide-react'
import type { Product } from '../types/inventory'

interface ProductAutocompleteProps {
  products: Product[]
  value: string
  onChange: (productId: string) => void
  placeholder?: string
  ariaLabel?: string
  disabled?: boolean
}

function formatInr(paise: number): string {
  const rupees = Math.floor(paise / 100).toLocaleString('en-IN')
  const cents = String(paise % 100).padStart(2, '0')
  return `₹${rupees}.${cents}`
}

function HighlightMatch({ text, query }: { text: string; query: string }) {
  const q = query.trim()
  if (!q) return <>{text}</>
  const idx = text.toLowerCase().indexOf(q.toLowerCase())
  if (idx === -1) return <>{text}</>
  return (
    <>
      {text.slice(0, idx)}
      <mark className="autocomplete-mark">{text.slice(idx, idx + q.length)}</mark>
      {text.slice(idx + q.length)}
    </>
  )
}

export function ProductAutocomplete({
  products,
  value,
  onChange,
  placeholder = 'Search product by name or SKU...',
  ariaLabel = 'Search and select product',
  disabled = false,
}: ProductAutocompleteProps) {
  const listboxId = useId()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)

  const selectedProduct = useMemo(
    () => products.find((p) => String(p.product_id) === value) ?? null,
    [products, value],
  )

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return products
    return products.filter(
      (p) =>
        p.name.toLowerCase().includes(q)
        || p.sku.toLowerCase().includes(q)
        || (p.category ?? '').toLowerCase().includes(q),
    )
  }, [products, query])

  useEffect(() => {
    function handleOutside(event: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [])

  const displayValue = open
    ? query
    : selectedProduct
      ? `${selectedProduct.name} (${selectedProduct.sku}) — ${formatInr(Math.round(selectedProduct.unit_price * 100))}`
      : query

  function selectProduct(product: Product) {
    onChange(String(product.product_id))
    setQuery('')
    setOpen(false)
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (!open && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
      e.preventDefault()
      setOpen(true)
      setActiveIndex(0)
      return
    }
    if (!open) return

    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActiveIndex((prev) => (filtered.length === 0 ? 0 : (prev + 1) % filtered.length))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActiveIndex((prev) => (filtered.length === 0 ? 0 : (prev - 1 + filtered.length) % filtered.length))
    } else if (e.key === 'Enter') {
      if (filtered[activeIndex]) {
        e.preventDefault()
        selectProduct(filtered[activeIndex])
      }
    } else if (e.key === 'Escape') {
      e.preventDefault()
      setOpen(false)
      setQuery('')
    }
  }

  return (
    <div className="autocomplete-wrapper" ref={containerRef}>
      <div className="autocomplete-input-row">
        <Search size={15} className="autocomplete-icon" aria-hidden="true" />
        <input
          aria-activedescendant={open && filtered[activeIndex] ? `${listboxId}-opt-${filtered[activeIndex].product_id}` : undefined}
          aria-autocomplete="list"
          aria-controls={listboxId}
          aria-expanded={open}
          aria-label={ariaLabel}
          className="autocomplete-input"
          disabled={disabled}
          onChange={(e) => {
            setQuery(e.target.value)
            setOpen(true)
            setActiveIndex(0)
            if (value) onChange('')
          }}
          onFocus={() => {
            setOpen(true)
            setActiveIndex(0)
          }}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          role="combobox"
          type="text"
          value={displayValue}
        />
        <button
          aria-label="Toggle product list"
          className="autocomplete-toggle"
          disabled={disabled}
          onClick={() => setOpen((prev) => !prev)}
          tabIndex={-1}
          type="button"
        >
          <ChevronDown size={15} aria-hidden="true" />
        </button>
      </div>

      {open && (
        <ul className="autocomplete-menu" id={listboxId} role="listbox">
          {filtered.length === 0 ? (
            <li className="autocomplete-empty">No matching products found.</li>
          ) : (
            filtered.map((p, idx) => {
              const isSelected = String(p.product_id) === value
              const isActive = idx === activeIndex
              return (
                <li
                  aria-selected={isSelected}
                  className={`autocomplete-option ${isActive ? 'autocomplete-option--active' : ''} ${isSelected ? 'autocomplete-option--selected' : ''}`}
                  id={`${listboxId}-opt-${p.product_id}`}
                  key={p.product_id}
                  onMouseDown={(e) => {
                    e.preventDefault()
                    selectProduct(p)
                  }}
                  onMouseEnter={() => setActiveIndex(idx)}
                  role="option"
                >
                  <div className="autocomplete-option-main">
                    <span className="autocomplete-option-name">
                      <HighlightMatch query={query} text={p.name} />
                    </span>
                    <span className="autocomplete-option-sku">
                      <HighlightMatch query={query} text={p.sku} />
                    </span>
                  </div>
                  <div className="autocomplete-option-meta">
                    <strong>{formatInr(Math.round(p.unit_price * 100))}</strong>
                    <span className={p.stock_quantity <= p.low_stock_threshold ? 'autocomplete-stock-low' : 'autocomplete-stock-ok'}>
                      Stock: {p.stock_quantity} {p.unit}
                    </span>
                  </div>
                </li>
              )
            })
          )}
        </ul>
      )}
    </div>
  )
}
