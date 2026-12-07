import { CalendarDays, Pencil, Trash2, X } from 'lucide-react'
import { Modal } from './Modal'
import { StockStatus } from './StockStatus'
import type { Product } from '../types/inventory'

interface ProductDetailsPanelProps {
  product: Product
  onClose: () => void
  onEdit: () => void
  onDelete: () => void
  onToggleActive?: () => void
}

const money = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  maximumFractionDigits: 2,
})

const date = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})

export function ProductDetailsPanel({
  product,
  onClose,
  onEdit,
  onDelete,
  onToggleActive,
}: ProductDetailsPanelProps) {
  const isActive = product.is_active ?? true
  const unit = product.unit ?? 'piece'
  const category = product.category ?? 'general'
  const aliases = product.aliases ?? []
  return (
    <Modal
      title={product.name}
      description="Product details"
      onClose={onClose}
      className="dialog--details"
    >
      <header className="details-header">
        <p className="panel-eyebrow">Stock and product information</p>
        <button className="icon-button" onClick={onClose} aria-label="Close product details">
          <X aria-hidden="true" size={19} />
        </button>
      </header>
        <div className="details-body">
          <div className="detail-sku">
            <span>SKU</span>
            <strong>{product.sku}</strong>
          </div>
          <div className={`stock-tile ${product.is_low_stock ? 'stock-tile--low' : ''} ${product.stock_quantity === 0 ? 'stock-tile--out' : ''}`}>
            <div>
              <span>Available stock</span>
              <strong>{product.stock_quantity.toLocaleString('en-IN')}</strong>
              <small>{unit} on hand</small>
            </div>
            <StockStatus product={product} />
          </div>
          <dl className="detail-list">
            <div><dt>Unit price</dt><dd>{money.format(product.unit_price)}</dd></div>
            <div><dt>Low-stock threshold</dt><dd>{product.low_stock_threshold.toLocaleString('en-IN')} units</dd></div>
            <div><dt>Category</dt><dd>{category}</dd></div>
            <div><dt>Unit</dt><dd>{unit}</dd></div>
            <div><dt>Status</dt><dd>{isActive ? 'Active' : 'Inactive'}</dd></div>
            <div><dt>Aliases</dt><dd>{aliases.length > 0 ? aliases.join(', ') : 'None'}</dd></div>
            <div><dt>Product ID</dt><dd>#{product.product_id}</dd></div>
            <div><dt>Created</dt><dd><CalendarDays size={14} aria-hidden="true" />{date.format(new Date(product.created_at))}</dd></div>
            <div><dt>Last updated</dt><dd><CalendarDays size={14} aria-hidden="true" />{date.format(new Date(product.updated_at))}</dd></div>
          </dl>
          <p className="threshold-note">
            {product.stock_quantity <= product.low_stock_threshold
              ? `Restock soon: quantity is at or below your ${product.low_stock_threshold}-unit alert.`
              : `${product.stock_quantity - product.low_stock_threshold} units above your low-stock alert.`}
          </p>
        </div>
        <footer className="details-footer">
          <button className="button button--quiet" onClick={onDelete}>
            <Trash2 size={16} aria-hidden="true" /> Delete
          </button>
          {onToggleActive && (
            <button className="button button--outline" onClick={onToggleActive}>
              {isActive ? 'Deactivate' : 'Reactivate'}
            </button>
          )}
          <button className="button button--primary" onClick={onEdit}>
            <Pencil size={16} aria-hidden="true" /> Edit product
          </button>
        </footer>
    </Modal>
  )
}
