import { CircleAlert, CircleCheck, CircleX } from 'lucide-react'
import type { Product } from '../types/inventory'

export function StockStatus({ product }: { product: Product }) {
  if (product.stock_quantity === 0) {
    return (
      <span className="stock-status stock-status--out">
        <CircleX aria-hidden="true" size={15} />
        Out of stock
      </span>
    )
  }

  if (product.is_low_stock) {
    return (
      <span className="stock-status stock-status--low">
        <CircleAlert aria-hidden="true" size={15} />
        Low stock
      </span>
    )
  }

  return (
    <span className="stock-status stock-status--good">
      <CircleCheck aria-hidden="true" size={15} />
      In stock
    </span>
  )
}
