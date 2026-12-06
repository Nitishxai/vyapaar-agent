import { useState, type FormEvent } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Modal } from './Modal'
import type { Product } from '../types/inventory'

interface DeleteProductDialogProps {
  product: Product
  deleting: boolean
  error?: string
  onClose: () => void
  onRefresh: () => void
  onConfirm: () => Promise<void>
}

export function DeleteProductDialog({
  product,
  deleting,
  error = '',
  onClose,
  onRefresh,
  onConfirm,
}: DeleteProductDialogProps) {
  const [confirmation, setConfirmation] = useState('')

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (confirmation === 'DELETE') void onConfirm()
  }

  return (
    <Modal
      title="Delete this product?"
      description="This permanently removes the product from your inventory. This action cannot be undone."
      onClose={onClose}
      dismissible={!deleting}
      className="dialog--delete"
    >
      <div className="delete-product">
        <div className="delete-mark"><AlertTriangle aria-hidden="true" size={20} /></div>
        <div>
          <strong>{product.name}</strong>
          <span>{product.sku}</span>
        </div>
      </div>
      <form onSubmit={handleSubmit}>
        <label className="confirm-label" htmlFor="delete-confirmation">
          Type <strong>DELETE</strong> to confirm
        </label>
        <input
          id="delete-confirmation"
          autoComplete="off"
          value={confirmation}
          disabled={deleting}
          onChange={(event) => setConfirmation(event.target.value)}
          placeholder="DELETE"
        />
        {error && (
          <>
            <p className="form-error" role="alert">{error}</p>
            <button className="button button--quiet" type="button" onClick={onRefresh}>
              Refresh inventory
            </button>
          </>
        )}
        <div className="dialog-actions">
          <button className="button button--quiet" type="button" onClick={onClose} disabled={deleting}>
            Keep product
          </button>
          <button
            className="button button--danger"
            type="submit"
            disabled={deleting || confirmation !== 'DELETE'}
          >
            {deleting ? 'Deleting…' : 'Delete product'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
