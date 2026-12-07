import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowDownUp,
  Check,
  ChevronRight,
  CircleHelp,
  LoaderCircle,
  MessageSquareText,
  PackageOpen,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Trash2,
  Wifi,
  WifiOff,
} from 'lucide-react'
import './App.css'
import { DeleteProductDialog } from './components/DeleteProductDialog'
import { ProductDetailsPanel } from './components/ProductDetailsPanel'
import { ProductFormDialog } from './components/ProductFormDialog'
import { StockStatus } from './components/StockStatus'
import { InventoryApiError, inventoryApi } from './lib/mcpInventoryApi'
import type {
  InventoryApi,
  Product,
  ProductInput,
  ServerInfo,
} from './types/inventory'

interface AppProps {
  api?: InventoryApi
}

type FormMode = 'create' | 'edit' | null
type StockFilter = 'all' | 'low' | 'inactive'
type ConnectionState = 'connecting' | 'connected' | 'disconnected' | 'error'

const currency = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  maximumFractionDigits: 2,
})

function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

function connectionStateFor(error: unknown): ConnectionState {
  return error instanceof InventoryApiError
    && (error.kind === 'server' || error.kind === 'protocol')
    ? 'error'
    : 'disconnected'
}

function App({ api = inventoryApi }: AppProps) {
  const [products, setProducts] = useState<Product[]>([])
  const [productCount, setProductCount] = useState(0)
  const [lowStockCount, setLowStockCount] = useState(0)
  const [serverInfo, setServerInfo] = useState<ServerInfo | null>(null)
  const [connectionState, setConnectionState] = useState<ConnectionState>('connecting')
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [hasLoadedData, setHasLoadedData] = useState(false)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [actionError, setActionError] = useState('')
  const [toast, setToast] = useState('')
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<StockFilter>('all')
  const [categoryFilter, setCategoryFilter] = useState<string>('all')
  const [sortAscending, setSortAscending] = useState(true)
  const [formMode, setFormMode] = useState<FormMode>(null)
  const [editingProduct, setEditingProduct] = useState<Product | undefined>()
  const [selectedProductId, setSelectedProductId] = useState<number | null>(null)
  const [selectedProduct, setSelectedProduct] = useState<Product | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<Product | null>(null)
  const hasLoadedDataRef = useRef(false)
  const refreshSequence = useRef(0)
  const detailRequestSequence = useRef(0)
  const savingRef = useRef(false)
  const deletingRef = useRef(false)

  const refresh = useCallback(async () => {
    const sequence = ++refreshSequence.current

    try {
      const [allResult, lowResult, infoResult] = await Promise.allSettled([
        Promise.resolve().then(() => api.listProducts()),
        Promise.resolve().then(() => api.getLowStockProducts()),
        Promise.resolve().then(() => api.getServerInfo()),
      ])

      if (sequence !== refreshSequence.current) return

      if (allResult.status === 'rejected') {
        const message = messageFrom(allResult.reason)
        setConnectionState(connectionStateFor(allResult.reason))
        if (!hasLoadedDataRef.current) setLoadError(message)
        else setActionError(`Could not refresh inventory. Showing the last loaded data: ${message}`)
        return
      }

      const all = allResult.value
      const warnings: string[] = []
      setProducts(all.products)
      setProductCount(all.count)
      if (lowResult.status === 'fulfilled') {
        setLowStockCount(lowResult.value.count)
      } else {
        setLowStockCount(all.products.filter((product) => product.is_low_stock).length)
        warnings.push(`Low-stock alerts could not refresh: ${messageFrom(lowResult.reason)}`)
      }
      if (infoResult.status === 'fulfilled') {
        setServerInfo(infoResult.value)
      } else {
        setServerInfo(null)
        warnings.push(`Server details could not refresh: ${messageFrom(infoResult.reason)}`)
      }

      hasLoadedDataRef.current = true
      setHasLoadedData(true)
      setLoadError('')
      setActionError(warnings.join(' '))
      setConnectionState(warnings.length > 0 ? 'error' : 'connected')
    } finally {
      if (sequence === refreshSequence.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [api])

  function beginRefresh() {
    setConnectionState('connecting')
    if (hasLoadedDataRef.current) setRefreshing(true)
    else setLoading(true)
  }

  function refreshFromUser() {
    beginRefresh()
    void refresh()
  }

  useEffect(() => {
    let active = true
    queueMicrotask(() => {
      if (active) void refresh()
    })
    return () => {
      active = false
    }
  }, [refresh])

  useEffect(() => {
    if (!toast) return
    const timer = window.setTimeout(() => setToast(''), 4200)
    return () => window.clearTimeout(timer)
  }, [toast])

  const categories = useMemo(() => {
    const unique = new Set<string>()
    for (const product of products) {
      unique.add(product.category ?? 'general')
    }
    return Array.from(unique).sort((a, b) => a.localeCompare(b))
  }, [products])

  const visibleProducts = useMemo(() => {
    const normalizedSearch = search.trim().toLocaleLowerCase()
    const filtered = products.filter((product) => {
      if (filter === 'low' && (!product.is_low_stock || product.is_active === false)) return false
      if (filter === 'inactive' && product.is_active !== false) return false
      if (categoryFilter !== 'all' && (product.category ?? 'general').toLocaleLowerCase() !== categoryFilter.toLocaleLowerCase()) return false
      if (!normalizedSearch) return true
      return (
        product.name.toLocaleLowerCase().includes(normalizedSearch) ||
        product.sku.toLocaleLowerCase().includes(normalizedSearch) ||
        (product.category ?? 'general').toLocaleLowerCase().includes(normalizedSearch) ||
        (product.aliases ?? []).some((alias) => alias.toLocaleLowerCase().includes(normalizedSearch))
      )
    })
    return filtered.sort((left, right) => {
      const order = left.name.localeCompare(right.name, undefined, {
        sensitivity: 'base',
      })
      return sortAscending ? order : -order
    })
  }, [categoryFilter, filter, products, search, sortAscending])

  const totalStock = useMemo(
    () => products.reduce((sum, product) => sum + product.stock_quantity, 0),
    [products],
  )

  const closeForm = useCallback(() => {
    if (savingRef.current) return
    setFormMode(null)
    setEditingProduct(undefined)
  }, [])

  const closeDelete = useCallback(() => {
    if (!deletingRef.current) setDeleteTarget(null)
  }, [])

  function clearProductDetails() {
    detailRequestSequence.current += 1
    setSelectedProductId(null)
    setSelectedProduct(null)
    setDetailLoading(false)
  }

  async function showProduct(productId: number) {
    const requestSequence = ++detailRequestSequence.current
    setSelectedProductId(productId)
    setSelectedProduct(null)
    setDetailLoading(true)
    setActionError('')
    try {
      const product = await api.getProduct(productId)
      if (requestSequence !== detailRequestSequence.current) return
      setSelectedProduct(product)
      setConnectionState('connected')
    } catch (error) {
      if (requestSequence !== detailRequestSequence.current) return
      setActionError(`Could not load product details: ${messageFrom(error)}`)
      setConnectionState(connectionStateFor(error))
      setSelectedProductId(null)
    } finally {
      if (requestSequence === detailRequestSequence.current) {
        setDetailLoading(false)
      }
    }
  }

  function startCreate() {
    clearProductDetails()
    setActionError('')
    setEditingProduct(undefined)
    setFormMode('create')
  }

  function startEdit(product: Product) {
    clearProductDetails()
    setActionError('')
    setEditingProduct(product)
    setFormMode('edit')
  }

  async function saveProduct(input: ProductInput) {
    if (savingRef.current) return
    savingRef.current = true
    setSaving(true)
    setActionError('')
    try {
      const saved = formMode === 'edit' && editingProduct
        ? await api.updateProduct({ ...input, product_id: editingProduct.product_id })
        : await api.createProduct(input)
      setFormMode(null)
      setEditingProduct(undefined)
      setConnectionState('connected')
      setToast(formMode === 'edit' ? `${saved.name} updated.` : `${saved.name} added to inventory.`)
      beginRefresh()
      await refresh()
      setSelectedProductId(saved.product_id)
      setSelectedProduct(saved)
    } catch (error) {
      setConnectionState(connectionStateFor(error))
      setActionError(`Could not save product. Your entries are preserved: ${messageFrom(error)}`)
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }

  async function toggleProductActive(product: Product) {
    if (savingRef.current) return
    savingRef.current = true
    setSaving(true)
    setActionError('')
    const nextActive = !(product.is_active ?? true)
    try {
      const updated = await api.updateProduct({
        product_id: product.product_id,
        is_active: nextActive,
      })
      setConnectionState('connected')
      setToast(nextActive ? `${updated.name} reactivated.` : `${updated.name} deactivated.`)
      beginRefresh()
      await refresh()
      setSelectedProduct(updated)
    } catch (error) {
      setConnectionState(connectionStateFor(error))
      setActionError(`Could not update product status: ${messageFrom(error)}`)
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }

  function askDelete(product: Product) {
    clearProductDetails()
    setDeleteTarget(product)
    setActionError('')
  }

  async function confirmDelete() {
    if (!deleteTarget || deletingRef.current) return
    deletingRef.current = true
    setDeleting(true)
    setActionError('')
    try {
      await api.deleteProduct(deleteTarget.product_id, 'DELETE')
      const deletedName = deleteTarget.name
      setDeleteTarget(null)
      setConnectionState('connected')
      setToast(`${deletedName} deleted.`)
      beginRefresh()
      await refresh()
    } catch (error) {
      setConnectionState(connectionStateFor(error))
      setActionError(`Could not delete product. Refresh inventory before trying again: ${messageFrom(error)}`)
    } finally {
      deletingRef.current = false
      setDeleting(false)
    }
  }

  function openLowStock() {
    setFilter('low')
    document.getElementById('product-search')?.focus()
  }

  const noProducts = hasLoadedData && products.length === 0
  const noSearchMatches = products.length > 0 && visibleProducts.length === 0
  const connectionLabels: Record<ConnectionState, string> = {
    connecting: 'Connecting to server',
    connected: 'Local server connected',
    disconnected: 'Server unavailable',
    error: 'Server returned an error',
  }
  const connectionLabel = connectionLabels[connectionState]
  const connectionIcon = connectionState === 'connected'
    ? <Wifi size={15} aria-hidden="true" />
    : connectionState === 'connecting'
      ? <LoaderCircle className="spin" size={15} aria-hidden="true" />
      : <WifiOff size={15} aria-hidden="true" />

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to main content</a>
      <header className="topbar">
        <a className="brand" href="/" aria-label="Vyapaar Agent home">
          <span className="brand-mark" aria-hidden="true">v.</span>
          <span>vyapaar<span className="brand-period">.</span></span>
        </a>
        <nav className="main-nav" aria-label="Main navigation">
          <span className="nav-item nav-item--active"><PackageOpen size={17} aria-hidden="true" />Inventory</span>
          <a className="nav-item nav-item--link" href="/order">
            <MessageSquareText size={17} aria-hidden="true" />
            Customer chat
          </a>
          <a className="nav-item nav-item--link" href="/dashboard">
            Owner dashboard
          </a>
        </nav>
        <div className="topbar-right">
          <span
            className={`connection-pill connection-pill--${connectionState}`}
            role="status"
            aria-live="polite"
            aria-label={connectionLabel}
          >
            {connectionIcon}
            <span>{connectionLabel}</span>
          </span>
          <span className="avatar" aria-label="Local workspace">V</span>
        </div>
      </header>

      <main id="main-content" className="workspace" tabIndex={-1}>
        <div className="page-heading">
          <div>
            <h1>Inventory</h1>
            <p>Every product, accounted for.</p>
          </div>
          <button className="button button--primary add-product-button" onClick={startCreate}>
            <Plus size={18} strokeWidth={2.5} aria-hidden="true" />
            Add product
          </button>
        </div>

        {loadError && (
          <div className="notice notice--error" role="alert">
            <WifiOff size={19} aria-hidden="true" />
            <div><strong>Inventory is unavailable</strong><span>{loadError}</span></div>
            <button className="button button--quiet" onClick={refreshFromUser} disabled={loading}>
              <RefreshCw size={15} aria-hidden="true" className={loading ? 'spin' : ''} />
              {loading ? 'Retrying…' : 'Retry'}
            </button>
          </div>
        )}

        {actionError && !formMode && !deleteTarget && (
          <div className="notice notice--error action-notice" role="alert">
            <AlertTriangle size={18} aria-hidden="true" />
            <span>{actionError}</span>
            <button className="icon-button" aria-label="Dismiss error" onClick={() => setActionError('')}>×</button>
          </div>
        )}

        {!loadError && lowStockCount > 0 && (
          <section className="restock-banner" aria-label="Low stock alert">
            <div className="restock-symbol"><AlertTriangle size={19} aria-hidden="true" /></div>
            <div className="restock-copy">
              <strong>{lowStockCount} {lowStockCount === 1 ? 'product needs' : 'products need'} attention</strong>
              <span>Stock is at or below its alert threshold. Review these items before they run out.</span>
            </div>
            <button className="restock-link" onClick={openLowStock}>
              Review low stock <ChevronRight size={16} aria-hidden="true" />
            </button>
          </section>
        )}

        <section className="summary-grid" aria-label="Inventory summary" aria-busy={loading}>
          <article className="summary-tile summary-tile--products">
            <span className="summary-label">Total products</span>
            <strong className="summary-value">{hasLoadedData ? productCount.toLocaleString('en-IN') : '—'}</strong>
            <span className="summary-detail"><PackageOpen size={15} aria-hidden="true" />In your catalogue</span>
          </article>
          <article className="summary-tile summary-tile--stock">
            <span className="summary-label">Units in stock</span>
            <strong className="summary-value">{hasLoadedData ? totalStock.toLocaleString('en-IN') : '—'}</strong>
            <span className="summary-detail"><ArrowDownUp size={15} aria-hidden="true" />Across all products</span>
          </article>
          <button
            className={`summary-tile summary-tile--alerts ${filter === 'low' ? 'summary-tile--selected' : ''}`}
            onClick={() => setFilter(filter === 'low' ? 'all' : 'low')}
            aria-pressed={filter === 'low'}
          >
            <span className="summary-label">Low stock</span>
            <strong className="summary-value">{hasLoadedData ? lowStockCount.toLocaleString('en-IN') : '—'}</strong>
            <span className="summary-detail"><AlertTriangle size={15} aria-hidden="true" />At or below threshold</span>
            <span className="tile-arrow"><ChevronRight size={17} aria-hidden="true" /></span>
          </button>
        </section>

        <section className="catalogue" aria-labelledby="catalogue-title" aria-busy={loading || refreshing}>
          <div className="catalogue-heading">
            <div>
              <h2 id="catalogue-title">Product catalogue</h2>
              <p>
                {loading
                  ? 'Loading your products…'
                  : !hasLoadedData
                    ? 'Inventory data unavailable'
                    : `${visibleProducts.length} of ${productCount} products`}
              </p>
            </div>
            <button className="button button--outline" onClick={refreshFromUser} disabled={loading || refreshing}>
              <RefreshCw size={15} aria-hidden="true" className={refreshing ? 'spin' : ''} />
              {refreshing ? 'Refreshing…' : 'Refresh'}
            </button>
          </div>
          <div className="catalogue-toolbar">
            <label className="search-field" htmlFor="product-search">
              <Search size={17} aria-hidden="true" />
              <input
                id="product-search"
                type="search"
                aria-label="Search product name, SKU, or alias"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search product name, SKU, or alias"
              />
              {search && <span className="search-count">{visibleProducts.length} found</span>}
            </label>
            <div className="filter-actions">
              <select
                className="filter-button"
                aria-label="Filter by category"
                value={categoryFilter}
                onChange={(event) => setCategoryFilter(event.target.value)}
              >
                <option value="all">All categories</option>
                {categories.map((cat) => (
                  <option key={cat} value={cat}>{cat}</option>
                ))}
              </select>
              <button
                className={`filter-button ${filter === 'low' ? 'filter-button--active' : ''}`}
                aria-label="Filter to low-stock products"
                onClick={() => setFilter(filter === 'low' ? 'all' : 'low')}
                aria-pressed={filter === 'low'}
              >
                <SlidersHorizontal size={16} aria-hidden="true" />
                Low stock
                {lowStockCount > 0 && <span className="filter-count">{lowStockCount}</span>}
              </button>
              <button
                className={`filter-button ${filter === 'inactive' ? 'filter-button--active' : ''}`}
                aria-label="Filter to inactive products"
                onClick={() => setFilter(filter === 'inactive' ? 'all' : 'inactive')}
                aria-pressed={filter === 'inactive'}
              >
                Inactive
              </button>
              <button
                className="icon-button sort-button"
                onClick={() => setSortAscending((current) => !current)}
                aria-label={`Sort by product name ${sortAscending ? 'descending' : 'ascending'}`}
                title="Sort by product name"
              >
                <ArrowDownUp size={17} aria-hidden="true" />
              </button>
            </div>
          </div>

          <div className="table-scroll">
            <table className="product-table">
              <thead>
                <tr>
                  <th scope="col" className="product-column">Product</th>
                  <th scope="col">SKU</th>
                  <th scope="col" className="numeric">Unit price</th>
                  <th scope="col" className="numeric">In stock</th>
                  <th scope="col">Unit</th>
                  <th scope="col" className="numeric">Alert at</th>
                  <th scope="col">Status</th>
                  <th scope="col"><span className="visually-hidden">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {loading && !hasLoadedData && Array.from({ length: 5 }, (_, index) => (
                  <tr className="skeleton-row" key={`skeleton-${index}`} aria-hidden="true">
                    <td><span className="skeleton skeleton--product" /></td>
                    <td><span className="skeleton skeleton--sku" /></td>
                    <td><span className="skeleton skeleton--number" /></td>
                    <td><span className="skeleton skeleton--number" /></td>
                    <td><span className="skeleton skeleton--sku" /></td>
                    <td><span className="skeleton skeleton--number" /></td>
                    <td><span className="skeleton skeleton--status" /></td>
                    <td />
                  </tr>
                ))}
                {!loading && visibleProducts.map((product) => (
                  <tr
                    className={`product-row ${selectedProductId === product.product_id ? 'product-row--selected' : ''}`}
                    key={product.product_id}
                  >
                    <td className="product-cell">
                      <button className="product-name-button" onClick={() => void showProduct(product.product_id)}>
                        <span className={`product-glyph ${product.is_low_stock ? 'product-glyph--low' : ''}`}>
                          <PackageOpen size={17} aria-hidden="true" />
                        </span>
                        <span className="product-name-stack">
                          <strong>
                            {product.name}
                            {product.is_active === false && ' (Inactive)'}
                          </strong>
                          <small>
                            Product #{product.product_id} · {product.category ?? 'general'}
                            {(product.aliases ?? []).length > 0 ? ` · ${(product.aliases ?? []).slice(0, 2).join(', ')}` : ''}
                          </small>
                        </span>
                      </button>
                    </td>
                    <td><span className="sku-value">{product.sku}</span></td>
                    <td className="numeric">{currency.format(product.unit_price)}</td>
                    <td className={`numeric stock-quantity ${product.is_low_stock ? 'stock-quantity--low' : ''}`}>
                      {product.stock_quantity.toLocaleString('en-IN')}
                    </td>
                    <td>{product.unit ?? 'piece'}</td>
                    <td className="numeric threshold-value">{product.low_stock_threshold.toLocaleString('en-IN')}</td>
                    <td><StockStatus product={product} /></td>
                    <td className="row-actions">
                      <button className="icon-button row-action" aria-label={`View ${product.name}`} onClick={() => void showProduct(product.product_id)}>
                        <CircleHelp size={17} aria-hidden="true" />
                      </button>
                      <button className="icon-button row-action" aria-label={`Edit ${product.name}`} onClick={() => startEdit(product)}>
                        <Pencil size={16} aria-hidden="true" />
                      </button>
                      <button className="icon-button row-action row-action--danger" aria-label={`Delete ${product.name}`} onClick={() => askDelete(product)}>
                        <Trash2 size={16} aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {noProducts && (
            <div className="empty-state">
              <div className="empty-symbol"><PackageOpen size={25} aria-hidden="true" /></div>
              <h3>Your inventory starts here</h3>
              <p>Add your first product to keep its price, quantity, and stock alerts in one place.</p>
              <button className="button button--primary" onClick={startCreate}>
                <Plus size={17} aria-hidden="true" />Add your first product
              </button>
            </div>
          )}
          {noSearchMatches && (
            <div className="empty-state empty-state--compact">
              <div className="empty-symbol"><Search size={22} aria-hidden="true" /></div>
              <h3>{filter === 'low' && !search ? 'Nothing needs restocking' : 'No products found'}</h3>
              <p>{filter === 'low' && !search ? 'Every product is above its low-stock threshold.' : 'Try a different product name or SKU.'}</p>
              {(filter === 'low' || search) && (
                <button className="button button--quiet" onClick={() => { setFilter('all'); setSearch('') }}>
                  Clear search and filters
                </button>
              )}
            </div>
          )}
          {hasLoadedData && products.length > 0 && (
            <div className="table-footer">
              <span>Showing {visibleProducts.length} {visibleProducts.length === 1 ? 'product' : 'products'}</span>
              <span>
                {connectionState === 'connected'
                  ? 'Inventory synced from your local database'
                  : 'Showing the last successful inventory snapshot'}
                {connectionState === 'connected' && <Check size={14} aria-hidden="true" />}
              </span>
            </div>
          )}
        </section>

        <footer className="workspace-footer">
          <span>
            <span className={`connection-dot ${connectionState === 'disconnected' ? 'connection-dot--off' : ''} ${connectionState === 'error' ? 'connection-dot--error' : ''}`} />
            {connectionState === 'connected'
              ? serverInfo
                ? `Connected to NitroStack ${serverInfo.nitrostack_version}`
                : 'Connected to local inventory'
              : connectionLabel}
          </span>
          <span>Vyapaar Agent · Local inventory</span>
        </footer>
      </main>

      {detailLoading && (
        <div className="detail-loading" role="status">
          <LoaderCircle className="spin" size={22} aria-hidden="true" />
          Loading product details…
        </div>
      )}
      {selectedProduct && (
        <ProductDetailsPanel
          product={selectedProduct}
          onClose={clearProductDetails}
          onEdit={() => startEdit(selectedProduct)}
          onDelete={() => askDelete(selectedProduct)}
          onToggleActive={() => void toggleProductActive(selectedProduct)}
        />
      )}
      {formMode && (
        <ProductFormDialog
          key={`${formMode}-${editingProduct?.product_id ?? 'new'}`}
          product={formMode === 'edit' ? editingProduct : undefined}
          saving={saving}
          error={actionError}
          onClose={closeForm}
          onRefresh={refreshFromUser}
          onSubmit={saveProduct}
        />
      )}
      {deleteTarget && (
        <DeleteProductDialog
          product={deleteTarget}
          deleting={deleting}
          error={actionError}
          onClose={closeDelete}
          onRefresh={refreshFromUser}
          onConfirm={confirmDelete}
        />
      )}
      {toast && (
        <div className="toast-message" role="status" aria-live="polite" aria-label={toast}>
          <Check size={17} aria-hidden="true" />{toast}
          <button className="icon-button" aria-label="Dismiss notification" onClick={() => setToast('')}>×</button>
        </div>
      )}
    </div>
  )
}

export default App
