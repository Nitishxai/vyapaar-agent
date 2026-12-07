import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ClipboardCheck,
  CreditCard,
  FileDown,
  LayoutDashboard,
  Menu,
  Package,
  RefreshCw,
  Search,
  ShieldCheck,
  ShoppingBag,
  Users,
  X,
} from 'lucide-react'
import { OwnerLoginForm } from '../components/OwnerLoginForm'
import { ownerAuthApi, type OwnerAuthApi, type OwnerSession } from '../lib/authApi'
import { DashboardApiError, ownerDashboardApi } from '../lib/dashboardApi'
import { inventoryApi } from '../lib/mcpInventoryApi'
import { paymentApi as defaultPaymentApi } from '../lib/paymentApi'
import type {
  DashboardAuditEvent,
  DashboardBillingRecord,
  DashboardOrder,
  DashboardSection,
  DashboardSummary,
  OwnerDashboardApi,
} from '../types/dashboard'
import type { InventoryApi, Product } from '../types/inventory'
import type { PaymentSimulationApi } from '../types/payments'
import './OwnerDashboardPage.css'

interface OwnerDashboardPageProps {
  dashboardApi?: OwnerDashboardApi
  invApi?: Pick<InventoryApi, 'listProducts' | 'getLowStockProducts'>
  paymentApi?: Pick<PaymentSimulationApi, 'downloadInvoicePdf'>
  authApi?: OwnerAuthApi
}

const NAV_ITEMS: Array<{
  id: DashboardSection
  label: string
  icon: typeof LayoutDashboard
}> = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'orders', label: 'Orders', icon: ShoppingBag },
  { id: 'inventory', label: 'Inventory', icon: Package },
  { id: 'customers', label: 'Customers', icon: Users },
  { id: 'billing', label: 'Billing', icon: CreditCard },
  { id: 'ledger', label: 'Ledger', icon: BookOpen },
  { id: 'agent-activity', label: 'Agent Activity', icon: Activity },
  { id: 'approvals', label: 'Approvals', icon: ClipboardCheck },
  { id: 'audit', label: 'Audit', icon: ShieldCheck },
]

function formatInrFromPaise(paise: number): string {
  const rupees = Math.floor(paise / 100).toLocaleString('en-IN')
  const cents = String(paise % 100).padStart(2, '0')
  return `₹${rupees}.${cents}`
}

function formatInrFromFloat(amount: number): string {
  return formatInrFromPaise(Math.round(amount * 100))
}

export function OwnerDashboardPage({
  dashboardApi = ownerDashboardApi,
  invApi = inventoryApi,
  paymentApi = defaultPaymentApi,
  authApi = ownerAuthApi,
}: OwnerDashboardPageProps) {
  const [ownerSession, setOwnerSession] = useState<OwnerSession | null>(null)
  const [authChecking, setAuthChecking] = useState(true)
  const [section, setSection] = useState<DashboardSection>('overview')
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')

  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [orders, setOrders] = useState<DashboardOrder[]>([])
  const [products, setProducts] = useState<Product[]>([])
  const [billing, setBilling] = useState<DashboardBillingRecord[]>([])
  const [auditEvents, setAuditEvents] = useState<DashboardAuditEvent[]>([])
  const [inventoryError, setInventoryError] = useState('')

  const [orderStatusFilter, setOrderStatusFilter] = useState<string>('all')
  const [orderSearch, setOrderSearch] = useState('')
  const [expandedOrderId, setExpandedOrderId] = useState<number | null>(null)

  const [inventorySearch, setInventorySearch] = useState('')
  const [inventoryLowOnly, setInventoryLowOnly] = useState(false)

  const [billingStatusFilter, setBillingStatusFilter] = useState<string>('all')
  const [downloadOrderId, setDownloadOrderId] = useState<number | null>(null)
  const [downloadTokenInput, setDownloadTokenInput] = useState('')
  const [downloadingInvoice, setDownloadingInvoice] = useState(false)
  const [downloadError, setDownloadError] = useState('')

  const [auditEntityFilter, setAuditEntityFilter] = useState<string>('all')
  const [auditSearch, setAuditSearch] = useState('')

  const loadDashboard = useCallback(async (isRefresh = false) => {
    if (isRefresh) setRefreshing(true)
    else setLoading(true)
    setError('')
    setInventoryError('')

    try {
      const [summaryRes, ordersRes, billingRes, auditRes, productsRes] =
        await Promise.allSettled([
          dashboardApi.getSummary(),
          dashboardApi.listOrders(),
          dashboardApi.listBilling(),
          dashboardApi.listAuditEvents(),
          invApi.listProducts(),
        ])

      if (summaryRes.status === 'rejected') {
        throw summaryRes.reason
      }
      setSummary(summaryRes.value)
      setOrders(ordersRes.status === 'fulfilled' ? ordersRes.value.orders : [])
      setBilling(billingRes.status === 'fulfilled' ? billingRes.value.payments : [])
      setAuditEvents(auditRes.status === 'fulfilled' ? auditRes.value.events : [])

      if (productsRes.status === 'fulfilled') {
        setProducts(productsRes.value.products)
      } else {
        setProducts([])
        setInventoryError(
          productsRes.reason instanceof Error
            ? productsRes.reason.message
            : 'Could not load inventory via MCP.',
        )
      }
    } catch (cause) {
      if (
        cause instanceof DashboardApiError
        && (
          cause.code === 'UNAUTHENTICATED'
          || cause.code === 'SESSION_EXPIRED'
          || cause.code === 'SESSION_REVOKED'
        )
      ) {
        setOwnerSession(null)
        return
      }
      setError(
        cause instanceof Error
          ? cause.message
          : 'Could not load owner dashboard data.',
      )
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [dashboardApi, invApi])

  useEffect(() => {
    document.title = 'Owner Dashboard | Vyapaar Agent'
    let active = true
    const timeoutId = globalThis.setTimeout(() => {
      void authApi.getSession()
        .then((session) => {
          if (!active) return
          setOwnerSession(session)
          setAuthChecking(false)
          if (session) {
            void loadDashboard(false)
          } else {
            setLoading(false)
          }
        })
        .catch(() => {
          if (!active) return
          setOwnerSession(null)
          setAuthChecking(false)
          setLoading(false)
        })
    }, 0)
    return () => {
      active = false
      globalThis.clearTimeout(timeoutId)
    }
  }, [authApi, loadDashboard])

  const filteredOrders = useMemo(() => {
    const query = orderSearch.trim().toLowerCase()
    return orders.filter((order) => {
      if (orderStatusFilter !== 'all' && order.status !== orderStatusFilter) {
        return false
      }
      if (!query) return true
      return (
        String(order.order_id).includes(query)
        || order.customer_label.toLowerCase().includes(query)
        || order.items.some((item) => item.product_name.toLowerCase().includes(query))
      )
    })
  }, [orders, orderStatusFilter, orderSearch])

  const filteredProducts = useMemo(() => {
    const query = inventorySearch.trim().toLowerCase()
    return products.filter((product) => {
      if (inventoryLowOnly && !product.is_low_stock) return false
      if (!query) return true
      return (
        product.name.toLowerCase().includes(query)
        || product.sku.toLowerCase().includes(query)
      )
    })
  }, [products, inventorySearch, inventoryLowOnly])

  const lowStockProducts = useMemo(
    () => products.filter((product) => product.is_low_stock),
    [products],
  )

  const filteredBilling = useMemo(() => {
    if (billingStatusFilter === 'all') return billing
    return billing.filter((row) => row.status === billingStatusFilter)
  }, [billing, billingStatusFilter])

  const filteredAudit = useMemo(() => {
    const query = auditSearch.trim().toLowerCase()
    return auditEvents.filter((event) => {
      if (auditEntityFilter !== 'all' && event.entity_type !== auditEntityFilter) {
        return false
      }
      if (!query) return true
      return (
        event.action.toLowerCase().includes(query)
        || event.actor_id.toLowerCase().includes(query)
        || (event.entity_id ?? '').toLowerCase().includes(query)
      )
    })
  }, [auditEvents, auditEntityFilter, auditSearch])

  const pendingDraftOrders = useMemo(
    () => orders.filter((order) => order.status === 'draft'),
    [orders],
  )

  const pendingPayments = useMemo(
    () => billing.filter((row) => row.status === 'PENDING'),
    [billing],
  )

  async function handleAuthorizedInvoiceDownload(orderId: number) {
    if (!paymentApi.downloadInvoicePdf || downloadingInvoice) return
    const token = downloadTokenInput.trim()
    if (!token) {
      setDownloadError('An authorized invoice access token is required to download this PDF.')
      return
    }
    setDownloadingInvoice(true)
    setDownloadError('')
    try {
      const { blob, filename } = await paymentApi.downloadInvoicePdf(orderId, token)
      if (typeof URL.createObjectURL === 'function') {
        const url = URL.createObjectURL(blob)
        const anchor = document.createElement('a')
        anchor.href = url
        anchor.download = filename
        document.body.appendChild(anchor)
        anchor.click()
        anchor.remove()
        URL.revokeObjectURL(url)
      }
      setDownloadOrderId(null)
      setDownloadTokenInput('')
    } catch (cause) {
      setDownloadError(
        cause instanceof Error ? cause.message : 'Could not download invoice PDF.',
      )
    } finally {
      setDownloadingInvoice(false)
    }
  }

  return (
    <div className="owner-dashboard">
      <aside
        className={`dashboard-sidebar ${mobileNavOpen ? 'dashboard-sidebar--open' : ''}`}
        aria-label="Dashboard navigation"
      >
        <div className="dashboard-brand">
          <div>
            <span className="dashboard-brand-mark">v.</span>
            <strong>Vyapaar Agent</strong>
          </div>
          <button
            aria-label="Close navigation"
            className="dashboard-mobile-close"
            onClick={() => setMobileNavOpen(false)}
            type="button"
          >
            <X size={18} />
          </button>
        </div>

        <nav className="dashboard-nav">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = section === item.id
            return (
              <button
                key={item.id}
                aria-current={active ? 'page' : undefined}
                className={`dashboard-nav-item ${active ? 'dashboard-nav-item--active' : ''}`}
                onClick={() => {
                  setSection(item.id)
                  setMobileNavOpen(false)
                }}
                type="button"
              >
                <Icon size={17} aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            )
          })}
        </nav>

        <div className="dashboard-sidebar-footer">
          <a href="/">Inventory Manager</a>
          <a href="/order">Customer Order Chat</a>
        </div>
      </aside>

      <div className="dashboard-content">
        <header className="dashboard-topbar">
          <div className="dashboard-topbar-left">
            <button
              aria-label="Open navigation"
              className="dashboard-mobile-toggle"
              onClick={() => setMobileNavOpen(true)}
              type="button"
            >
              <Menu size={20} />
            </button>
            <div>
              <h1>Owner Dashboard</h1>
              <p>Live local SQLite &amp; MCP operational view (₹0 local mode)</p>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem' }}>
            {ownerSession && (
              <>
                <span className="muted-text">Signed in as {ownerSession.username}</span>
                <button
                  className="panel-link-btn"
                  onClick={() => {
                    void authApi.logout().finally(() => {
                      setOwnerSession(null)
                      setSummary(null)
                    })
                  }}
                  type="button"
                >
                  Sign out
                </button>
              </>
            )}
            <button
              className="dashboard-refresh-btn"
              disabled={!ownerSession || loading || refreshing}
              onClick={() => void loadDashboard(true)}
              type="button"
            >
              <RefreshCw
                className={refreshing ? 'dashboard-spin' : ''}
                size={16}
                aria-hidden="true"
              />
              {refreshing ? 'Refreshing...' : 'Refresh'}
            </button>
          </div>
        </header>

        <main className="dashboard-main" aria-busy={authChecking || loading}>
          {!authChecking && !ownerSession ? (
            <OwnerLoginForm
              authApi={authApi}
              onAuthenticated={(session) => {
                setOwnerSession(session)
                void loadDashboard(false)
              }}
            />
          ) : (
            <>
          {error && (
            <div className="dashboard-alert dashboard-alert--error" role="alert">
              <AlertTriangle size={18} aria-hidden="true" />
              <div>
                <strong>Could not load dashboard</strong>
                <p>{error}</p>
              </div>
              <button onClick={() => void loadDashboard(false)} type="button">
                Retry
              </button>
            </div>
          )}

          {loading ? (
            <div className="dashboard-skeleton-grid" aria-label="Loading dashboard">
              <div className="dashboard-skeleton-card" />
              <div className="dashboard-skeleton-card" />
              <div className="dashboard-skeleton-card" />
              <div className="dashboard-skeleton-card" />
            </div>
          ) : (
            <>
              {section === 'overview' && summary && (
                <section aria-labelledby="section-overview-title">
                  <h2 id="section-overview-title">Overview</h2>
                  <div className="kpi-grid">
                    <article className="kpi-card">
                      <span className="kpi-label">Total Orders</span>
                      <strong className="kpi-value">{summary.total_orders}</strong>
                      <span className="kpi-sub">
                        {summary.completed_orders} completed · {summary.pending_orders} pending
                      </span>
                    </article>
                    <article className="kpi-card">
                      <span className="kpi-label">Inventory Catalogue</span>
                      <strong className="kpi-value">{summary.total_products}</strong>
                      <span className="kpi-sub">
                        {summary.low_stock_count} low-stock alert(s)
                      </span>
                    </article>
                    <article className="kpi-card">
                      <span className="kpi-label">Simulated Payments (PAID_SIMULATED)</span>
                      <strong className="kpi-value">
                        {formatInrFromPaise(summary.paid_simulated_total_paise)}
                      </strong>
                      <span className="kpi-sub">
                        {summary.paid_simulated_count} simulated success · no real money
                      </span>
                    </article>
                    <article className="kpi-card">
                      <span className="kpi-label">Invoices &amp; Approvals</span>
                      <strong className="kpi-value">{summary.invoices_count}</strong>
                      <span className="kpi-sub">
                        {summary.pending_approvals_count} pending approval(s) · {summary.audit_events_count} audit event(s)
                      </span>
                    </article>
                  </div>

                  <div className="overview-panels">
                    <div className="dashboard-panel">
                      <div className="panel-header">
                        <h3>Low-Stock Products</h3>
                        <button
                          className="panel-link-btn"
                          onClick={() => setSection('inventory')}
                          type="button"
                        >
                          View inventory
                        </button>
                      </div>
                      {lowStockProducts.length === 0 ? (
                        <p className="empty-state">No products are currently at or below their low-stock threshold.</p>
                      ) : (
                        <ul className="compact-list">
                          {lowStockProducts.slice(0, 5).map((product) => (
                            <li key={product.product_id}>
                              <span>
                                <strong>{product.name}</strong> ({product.sku})
                              </span>
                              <span className="badge badge--warn">
                                {product.stock_quantity} left (min {product.low_stock_threshold})
                              </span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <div className="dashboard-panel">
                      <div className="panel-header">
                        <h3>Recent Activity</h3>
                        <button
                          className="panel-link-btn"
                          onClick={() => setSection('audit')}
                          type="button"
                        >
                          Open audit log
                        </button>
                      </div>
                      {auditEvents.length === 0 ? (
                        <p className="empty-state">No persisted audit events recorded yet.</p>
                      ) : (
                        <ul className="compact-list">
                          {auditEvents.slice(0, 5).map((event) => (
                            <li key={event.id}>
                              <span>
                                <strong>{event.action}</strong> ({event.entity_type} #{event.entity_id ?? '-'})
                              </span>
                              <span className="muted-text">
                                {new Date(event.created_at).toLocaleString()}
                              </span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>
                </section>
              )}

              {section === 'orders' && (
                <section aria-labelledby="section-orders-title">
                  <h2 id="section-orders-title">Orders</h2>
                  <div className="toolbar">
                    <label className="search-box">
                      <Search size={16} aria-hidden="true" />
                      <input
                        aria-label="Search orders"
                        onChange={(e) => setOrderSearch(e.target.value)}
                        placeholder="Search by order ID, customer, or item..."
                        type="search"
                        value={orderSearch}
                      />
                    </label>
                    <select
                      aria-label="Filter orders by status"
                      onChange={(e) => setOrderStatusFilter(e.target.value)}
                      value={orderStatusFilter}
                    >
                      <option value="all">All statuses</option>
                      <option value="draft">Draft</option>
                      <option value="confirmed">Confirmed</option>
                      <option value="paid">Paid / Completed</option>
                      <option value="cancelled">Cancelled</option>
                    </select>
                  </div>

                  {filteredOrders.length === 0 ? (
                    <p className="empty-state">No orders match the current filter.</p>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Order ID</th>
                            <th>Customer</th>
                            <th>Status</th>
                            <th>Items</th>
                            <th>Total</th>
                            <th>Details</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredOrders.map((order) => (
                            <tr key={order.order_id}>
                              <td>#{order.order_id}</td>
                              <td>{order.customer_label}</td>
                              <td>
                                <span className={`badge badge--${order.status}`}>
                                  {order.status}
                                </span>
                              </td>
                              <td>
                                {order.items
                                  .map((i) => `${i.quantity}${i.unit ? ` ${i.unit}` : ''} ${i.product_name}`)
                                  .join(', ')}
                              </td>
                              <td>{formatInrFromPaise(order.total_paise)}</td>
                              <td>
                                <button
                                  className="panel-link-btn"
                                  onClick={() =>
                                    setExpandedOrderId(
                                      expandedOrderId === order.order_id ? null : order.order_id,
                                    )
                                  }
                                  type="button"
                                >
                                  {expandedOrderId === order.order_id ? 'Hide' : 'Inspect'}
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {expandedOrderId !== null && (() => {
                    const selected = orders.find((o) => o.order_id === expandedOrderId)
                    if (!selected) return null
                    return (
                      <div className="dashboard-panel detail-card">
                        <h3>Order #{selected.order_id} Details</h3>
                        <p className="muted-text">
                          Customer: {selected.customer_label} · Status: {selected.status} · Updated:{' '}
                          {new Date(selected.updated_at).toLocaleString()}
                        </p>
                        <ul className="compact-list">
                          {selected.items.map((item, idx) => (
                            <li key={`${selected.order_id}-${item.product_id}-${idx}`}>
                              <span>
                                {item.product_name} × {item.quantity}
                                {item.unit ? ` (${item.unit})` : ''} @ {formatInrFromPaise(item.unit_price_paise)}
                              </span>
                              <strong>{formatInrFromPaise(item.line_total_paise)}</strong>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )
                  })()}
                </section>
              )}

              {section === 'inventory' && (
                <section aria-labelledby="section-inventory-title">
                  <h2 id="section-inventory-title">Inventory</h2>
                  {inventoryError && (
                    <div className="dashboard-alert dashboard-alert--warn" role="alert">
                      <AlertTriangle size={18} aria-hidden="true" />
                      <p>{inventoryError}</p>
                    </div>
                  )}
                  <div className="toolbar">
                    <label className="search-box">
                      <Search size={16} aria-hidden="true" />
                      <input
                        aria-label="Search inventory"
                        onChange={(e) => setInventorySearch(e.target.value)}
                        placeholder="Search by product name or SKU..."
                        type="search"
                        value={inventorySearch}
                      />
                    </label>
                    <label className="checkbox-filter">
                      <input
                        checked={inventoryLowOnly}
                        onChange={(e) => setInventoryLowOnly(e.target.checked)}
                        type="checkbox"
                      />
                      Low stock only
                    </label>
                  </div>

                  {filteredProducts.length === 0 ? (
                    <p className="empty-state">No inventory products match the current filter.</p>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Product</th>
                            <th>SKU</th>
                            <th>Stock</th>
                            <th>Low-Stock Threshold</th>
                            <th>Unit Price</th>
                            <th>Status</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredProducts.map((product) => (
                            <tr key={product.product_id}>
                              <td>{product.name}</td>
                              <td>{product.sku}</td>
                              <td>{product.stock_quantity}</td>
                              <td>{product.low_stock_threshold}</td>
                              <td>{formatInrFromFloat(product.unit_price)}</td>
                              <td>
                                {product.is_low_stock ? (
                                  <span className="badge badge--warn">Low stock</span>
                                ) : (
                                  <span className="badge badge--paid">In stock</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}

              {section === 'customers' && (
                <section aria-labelledby="section-customers-title">
                  <h2 id="section-customers-title">Customers</h2>
                  <div className="dashboard-alert dashboard-alert--info" role="note">
                    <Users size={18} aria-hidden="true" />
                    <p>
                      No dedicated customers table exists in the current SQLite schema.
                      Entries below reflect persisted walk-in / local web orders without fabricated profiles.
                    </p>
                  </div>
                  {orders.length === 0 ? (
                    <p className="empty-state">No customer orders have been persisted yet.</p>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Customer Label</th>
                            <th>Order Reference</th>
                            <th>Order Status</th>
                            <th>Order Total</th>
                            <th>Created</th>
                          </tr>
                        </thead>
                        <tbody>
                          {orders.map((order) => (
                            <tr key={order.order_id}>
                              <td>{order.customer_label}</td>
                              <td>#{order.order_id}</td>
                              <td>{order.status}</td>
                              <td>{formatInrFromPaise(order.total_paise)}</td>
                              <td>{new Date(order.created_at).toLocaleString()}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}

              {section === 'billing' && (
                <section aria-labelledby="section-billing-title">
                  <h2 id="section-billing-title">Billing &amp; Simulated Payments</h2>
                  <div className="dashboard-alert dashboard-alert--warn" role="note">
                    <CreditCard size={18} aria-hidden="true" />
                    <p>
                      <strong>SIMULATED — NO REAL MONEY TRANSFERRED.</strong>{' '}
                      All payment records are local simulations only.
                    </p>
                  </div>

                  <div className="toolbar">
                    <select
                      aria-label="Filter payments by status"
                      onChange={(e) => setBillingStatusFilter(e.target.value)}
                      value={billingStatusFilter}
                    >
                      <option value="all">All payment statuses</option>
                      <option value="PAID_SIMULATED">PAID_SIMULATED</option>
                      <option value="PENDING">PENDING</option>
                      <option value="PAYMENT_FAILED">PAYMENT_FAILED</option>
                      <option value="EXPIRED">EXPIRED</option>
                    </select>
                  </div>

                  {filteredBilling.length === 0 ? (
                    <p className="empty-state">No simulated payment records found.</p>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Payment ID</th>
                            <th>Order</th>
                            <th>Status</th>
                            <th>Order Total</th>
                            <th>Simulation Ref</th>
                            <th>Invoice</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredBilling.map((row) => (
                            <tr key={row.payment_id}>
                              <td>#{row.payment_id}</td>
                              <td>#{row.order_id} ({row.order_status})</td>
                              <td>
                                <span className={`badge badge--${row.status.toLowerCase()}`}>
                                  {row.status}
                                </span>
                              </td>
                              <td>{formatInrFromPaise(row.order_total_paise)}</td>
                              <td>{row.simulated_reference}</td>
                              <td>
                                {row.invoice_number ? (
                                  <div className="invoice-cell">
                                    <span>{row.invoice_number}</span>
                                    <button
                                      className="panel-link-btn"
                                      onClick={() => {
                                        setDownloadOrderId(row.order_id)
                                        setDownloadError('')
                                      }}
                                      type="button"
                                    >
                                      <FileDown size={15} aria-hidden="true" />
                                      Authorized PDF
                                    </button>
                                  </div>
                                ) : (
                                  <span className="muted-text">Not issued</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {downloadOrderId !== null && (
                    <div className="dashboard-panel detail-card">
                      <h3>Authorized Invoice Download — Order #{downloadOrderId}</h3>
                      <p className="muted-text">
                        Enter the order&apos;s authorized invoice access token to download the PDF.
                      </p>
                      <div className="toolbar">
                        <input
                          aria-label="Invoice access token"
                          onChange={(e) => setDownloadTokenInput(e.target.value)}
                          placeholder="Paste invoice access token..."
                          type="password"
                          value={downloadTokenInput}
                        />
                        <button
                          className="dashboard-refresh-btn"
                          disabled={downloadingInvoice}
                          onClick={() => void handleAuthorizedInvoiceDownload(downloadOrderId)}
                          type="button"
                        >
                          {downloadingInvoice ? 'Downloading...' : 'Download PDF'}
                        </button>
                        <button
                          className="panel-link-btn"
                          onClick={() => {
                            setDownloadOrderId(null)
                            setDownloadTokenInput('')
                            setDownloadError('')
                          }}
                          type="button"
                        >
                          Cancel
                        </button>
                      </div>
                      {downloadError && (
                        <p className="error-text" role="alert">
                          {downloadError}
                        </p>
                      )}
                    </div>
                  )}
                </section>
              )}

              {section === 'ledger' && (
                <section aria-labelledby="section-ledger-title">
                  <h2 id="section-ledger-title">Ledger</h2>
                  <div className="dashboard-panel">
                    <h3>Financial Ledger Unavailable</h3>
                    <p className="empty-state">
                      F13 Financial Ledger is not implemented yet. No ledger entries are fabricated in this view.
                    </p>
                  </div>
                </section>
              )}

              {section === 'agent-activity' && (
                <section aria-labelledby="section-agent-title">
                  <h2 id="section-agent-title">Agent Activity</h2>
                  <div className="dashboard-alert dashboard-alert--info" role="note">
                    <Activity size={18} aria-hidden="true" />
                    <p>
                      Dedicated F11 live agent traces (SSE) are not implemented yet.
                      Only real persisted audit events from SQLite are shown below.
                    </p>
                  </div>
                  {auditEvents.length === 0 ? (
                    <p className="empty-state">No persisted activity recorded yet.</p>
                  ) : (
                    <ul className="compact-list">
                      {auditEvents.map((event) => (
                        <li key={event.id}>
                          <span>
                            <strong>{event.action}</strong> by {event.actor_type}/{event.actor_id} on{' '}
                            {event.entity_type} #{event.entity_id ?? '-'}
                          </span>
                          <span className="muted-text">
                            {new Date(event.created_at).toLocaleString()}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              )}

              {section === 'approvals' && (
                <section aria-labelledby="section-approvals-title">
                  <h2 id="section-approvals-title">Approvals</h2>
                  <div className="dashboard-alert dashboard-alert--info" role="note">
                    <CheckCircle2 size={18} aria-hidden="true" />
                    <p>
                      Supplier reorder approvals (F12) are not implemented yet.
                      Showing real pending customer order confirmations and pending payment simulations.
                    </p>
                  </div>

                  <div className="overview-panels">
                    <div className="dashboard-panel">
                      <h3>Pending Order Confirmations ({pendingDraftOrders.length})</h3>
                      {pendingDraftOrders.length === 0 ? (
                        <p className="empty-state">No draft orders awaiting confirmation.</p>
                      ) : (
                        <ul className="compact-list">
                          {pendingDraftOrders.map((order) => (
                            <li key={order.order_id}>
                              <span>
                                Order #{order.order_id} ({order.customer_label})
                              </span>
                              <strong>{formatInrFromPaise(order.total_paise)}</strong>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <div className="dashboard-panel">
                      <h3>Pending Simulated Payments ({pendingPayments.length})</h3>
                      {pendingPayments.length === 0 ? (
                        <p className="empty-state">No pending payment simulations.</p>
                      ) : (
                        <ul className="compact-list">
                          {pendingPayments.map((payment) => (
                            <li key={payment.payment_id}>
                              <span>
                                Payment #{payment.payment_id} for Order #{payment.order_id}
                              </span>
                              <strong>{formatInrFromPaise(payment.amount_paise)}</strong>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>
                </section>
              )}

              {section === 'audit' && (
                <section aria-labelledby="section-audit-title">
                  <h2 id="section-audit-title">Audit Log</h2>
                  <div className="toolbar">
                    <label className="search-box">
                      <Search size={16} aria-hidden="true" />
                      <input
                        aria-label="Search audit events"
                        onChange={(e) => setAuditSearch(e.target.value)}
                        placeholder="Search by action, actor, or entity ID..."
                        type="search"
                        value={auditSearch}
                      />
                    </label>
                    <select
                      aria-label="Filter audit events by entity type"
                      onChange={(e) => setAuditEntityFilter(e.target.value)}
                      value={auditEntityFilter}
                    >
                      <option value="all">All entity types</option>
                      <option value="order">Order</option>
                      <option value="simulated_payment">Simulated payment</option>
                      <option value="invoice">Invoice</option>
                    </select>
                  </div>

                  {filteredAudit.length === 0 ? (
                    <p className="empty-state">No audit events match the current filter.</p>
                  ) : (
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>ID</th>
                            <th>Action</th>
                            <th>Actor</th>
                            <th>Entity</th>
                            <th>Summary</th>
                            <th>Timestamp</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filteredAudit.map((event) => (
                            <tr key={event.id}>
                              <td>#{event.id}</td>
                              <td>{event.action}</td>
                              <td>{event.actor_type}/{event.actor_id}</td>
                              <td>{event.entity_type} #{event.entity_id ?? '-'}</td>
                              <td>{JSON.stringify(event.summary)}</td>
                              <td>{new Date(event.created_at).toLocaleString()}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}
            </>
          )}
            </>
          )}
        </main>
      </div>
    </div>
  )
}
