import { useCallback, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, FileDown, MessageSquareText, RotateCcw, LogOut, Search, Plus, Trash2 } from 'lucide-react'
import { BillingAnalytics } from './BillingAnalytics'
import { ProductAutocomplete } from './ProductAutocomplete'
import type { DemoApi, DemoOrder, DemoPaymentSession } from '../lib/demoApi'
import type {
  AgentRunDetail,
  AgentRunSummary,
  BusinessSummaryResponse,
  DashboardAuditEvent,
  DashboardBillingRecord,
  DashboardSection,
  SupplierReorder,
  SupplierReorderRecommendation,
  UdhaarCustomer,
  UdhaarLedgerEntry,
} from '../types/dashboard'
import type { Product } from '../types/inventory'

export type DemoSection = DashboardSection | 'demo-chat'

interface DemoWorkspacePanelProps {
  demoApi: DemoApi
  activeSection?: DemoSection
  onSectionChange?: (section: DemoSection) => void
  onExitDemo: () => void
}

function formatInr(paise: number): string {
  const rupees = Math.floor(paise / 100).toLocaleString('en-IN')
  const cents = String(paise % 100).padStart(2, '0')
  return `₹${rupees}.${cents}`
}

function makeKey(prefix: string): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

export function DemoWorkspacePanel({
  demoApi,
  activeSection,
  onSectionChange,
  onExitDemo,
}: DemoWorkspacePanelProps) {
  const [internalTab, setInternalTab] = useState<DemoSection>('overview')
  const tab = activeSection ?? internalTab
  const setTab = (next: DemoSection) => {
    setInternalTab(next)
    onSectionChange?.(next)
  }

  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [summary, setSummary] = useState<BusinessSummaryResponse | null>(null)
  const [products, setProducts] = useState<Product[]>([])
  const [customers, setCustomers] = useState<UdhaarCustomer[]>([])
  const [orders, setOrders] = useState<DemoOrder[]>([])
  const [billing, setBilling] = useState<DashboardBillingRecord[]>([])
  const [ledger, setLedger] = useState<UdhaarLedgerEntry[]>([])
  const [recommendations, setRecommendations] = useState<SupplierReorderRecommendation[]>([])
  const [reorders, setReorders] = useState<SupplierReorder[]>([])
  const [agentRuns, setAgentRuns] = useState<AgentRunSummary[]>([])
  const [selectedRun, setSelectedRun] = useState<AgentRunDetail | null>(null)
  const [auditEvents, setAuditEvents] = useState<DashboardAuditEvent[]>([])

  const [invSearch, setInvSearch] = useState('')
  const [invLowOnly, setInvLowOnly] = useState(false)
  const [prodName, setProdName] = useState('')
  const [prodSku, setProdSku] = useState('')
  const [prodPrice, setProdPrice] = useState('50')
  const [prodStock, setProdStock] = useState('10')
  const [prodThreshold, setProdThreshold] = useState('3')
  const [prodUnit, setProdUnit] = useState('pack')
  const [prodCategory, setProdCategory] = useState('general')
  const [prodAliases, setProdAliases] = useState('')
  const [editingProductId, setEditingProductId] = useState<number | null>(null)
  const [editPrice, setEditPrice] = useState('')
  const [editStock, setEditStock] = useState('')
  const [editThreshold, setEditThreshold] = useState('')

  const [custSearch, setCustSearch] = useState('')
  const [custOverdueOnly, setCustOverdueOnly] = useState(false)
  const [custName, setCustName] = useState('')
  const [custPhone, setCustPhone] = useState('')
  const [custLimit, setCustLimit] = useState('2500')
  const [selectedCustomerId, setSelectedCustomerId] = useState<number | null>(null)
  const [editingCustomerId, setEditingCustomerId] = useState<number | null>(null)
  const [editCustName, setEditCustName] = useState('')
  const [editCustPhone, setEditCustPhone] = useState('')
  const [editCustLimit, setEditCustLimit] = useState('')

  const [orderSearch, setOrderSearch] = useState('')
  const [orderFilter, setOrderFilter] = useState('all')
  const [orderLines, setOrderLines] = useState<Array<{ product_id: string; quantity: string }>>([{ product_id: '', quantity: '1' }])
  const [expandedOrderId, setExpandedOrderId] = useState<number | null>(null)
  const [activePayment, setActivePayment] = useState<DemoPaymentSession | null>(null)

  const [ledgerCustId, setLedgerCustId] = useState('')
  const [ledgerType, setLedgerType] = useState<'debit' | 'repayment'>('debit')
  const [ledgerAmount, setLedgerAmount] = useState('')
  const [ledgerDueDate, setLedgerDueDate] = useState('')
  const [ledgerMethod, setLedgerMethod] = useState('cash')
  const [ledgerNotes, setLedgerNotes] = useState('')

  const [supplierByProduct, setSupplierByProduct] = useState<Record<number, string>>({})
  const [auditSearch, setAuditSearch] = useState('')
  const [chatText, setChatText] = useState('')
  const [chatDraft, setChatDraft] = useState<{ status: string; order: DemoOrder | null; message: string } | null>(null)

  const refreshDemo = useCallback(async (initial = false) => {
    if (initial) setLoading(true)
    setError('')
    try {
      const tasks: Promise<unknown>[] = [
        demoApi.getSummary().then((sumRes) => {
          const rawSum = sumRes as unknown as { business_summary?: BusinessSummaryResponse } & BusinessSummaryResponse
          setSummary(rawSum.business_summary ?? rawSum)
        }),
        demoApi.listProducts().then((prodRes) => {
          setProducts(prodRes.products)
        }),
        demoApi.listCustomers().then((custRes) => {
          setCustomers(custRes.customers)
        }),
        demoApi.listOrders().then((ordRes) => {
          setOrders(ordRes.orders)
        }),
        (demoApi.listBilling ? demoApi.listBilling() : Promise.resolve({ payments: [], total: 0 })).then((billRes) => {
          setBilling(billRes.payments)
        }),
        (demoApi.listLedger ? demoApi.listLedger() : Promise.resolve({ entries: [], total: 0 })).then((ledRes) => {
          setLedger(ledRes.entries)
        }),
        (demoApi.listApprovals ? demoApi.listApprovals() : Promise.resolve({ recommendations: [], reorders: [] })).then((appRes) => {
          setRecommendations(appRes.recommendations)
          setReorders(appRes.reorders)
        }),
        (demoApi.listAgentRuns ? demoApi.listAgentRuns() : Promise.resolve({ runs: [], count: 0 })).then((runRes) => {
          setAgentRuns(runRes.runs)
        }),
        (demoApi.listAuditEvents ? demoApi.listAuditEvents() : Promise.resolve({ events: [], total: 0 })).then((audRes) => {
          setAuditEvents(audRes.events)
        }),
      ]
      const results = await Promise.allSettled(tasks)
      const firstRejected = results.find((r): r is PromiseRejectedResult => r.status === 'rejected')
      if (firstRejected) {
        const cause = firstRejected.reason
        setError(cause instanceof Error ? cause.message : 'Could not load demo workspace.')
      }
    } finally {
      setLoading(false)
    }
  }, [demoApi])

  useEffect(() => {
    const id = globalThis.setTimeout(() => {
      void refreshDemo(true)
    }, 0)
    return () => globalThis.clearTimeout(id)
  }, [refreshDemo])

  const filteredProducts = useMemo(() => {
    const q = invSearch.trim().toLowerCase()
    return products.filter((p) => {
      if (invLowOnly && !p.is_low_stock) return false
      if (!q) return true
      return p.name.toLowerCase().includes(q) || p.sku.toLowerCase().includes(q) || (p.category ?? '').toLowerCase().includes(q)
    })
  }, [products, invSearch, invLowOnly])

  const filteredCustomers = useMemo(() => {
    const q = custSearch.trim().toLowerCase()
    return customers.filter((c) => {
      if (custOverdueOnly && !c.is_overdue) return false
      if (!q) return true
      return c.name.toLowerCase().includes(q) || c.phone.toLowerCase().includes(q)
    })
  }, [customers, custSearch, custOverdueOnly])

  const filteredOrders = useMemo(() => {
    const q = orderSearch.trim().toLowerCase()
    return orders.filter((o) => {
      if (orderFilter !== 'all' && o.status !== orderFilter) return false
      if (!q) return true
      return String(o.order_id).includes(q) || o.items.some((i) => i.product_name.toLowerCase().includes(q))
    })
  }, [orders, orderSearch, orderFilter])

  const filteredAudit = useMemo(() => {
    const q = auditSearch.trim().toLowerCase()
    if (!q) return auditEvents
    return auditEvents.filter((e) =>
      e.action.toLowerCase().includes(q) || e.entity_type.toLowerCase().includes(q) || (e.entity_id ?? '').toLowerCase().includes(q),
    )
  }, [auditEvents, auditSearch])

  async function handleDownloadInvoice(orderId: number) {
    if (!demoApi.downloadInvoicePdf) return
    setError('')
    try {
      const { blob, filename } = await demoApi.downloadInvoicePdf(orderId)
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
      setNotice(`Downloaded ${filename}`)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not download demo invoice PDF.')
    }
  }

  async function runAction(fn: () => Promise<void>, successMsg?: string) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await fn()
      if (successMsg) setNotice(successMsg)
      await refreshDemo()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Demo action failed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
      <div
        className="dashboard-alert dashboard-alert--info"
        role="status"
        style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.75rem' }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap' }}>
          <AlertTriangle size={18} aria-hidden="true" />
          <strong>DEMO WORKSPACE — SAMPLE DATA</strong>
          <span className="muted-text">(Isolated SQLite sandbox; all payments are simulated)</span>
        </div>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
          <button className="panel-link-btn" onClick={() => setTab('demo-chat')} type="button">
            <MessageSquareText size={15} aria-hidden="true" />
            <span>Demo Order Chat</span>
          </button>
          <button
            className="dashboard-refresh-btn"
            disabled={busy}
            onClick={() => void runAction(async () => { await demoApi.resetDemo(); setActivePayment(null); setChatDraft(null) }, 'Demo workspace reset to sample data.')}
            type="button"
          >
            <RotateCcw size={15} aria-hidden="true" />
            <span>Reset Demo Data</span>
          </button>
          <button
            className="panel-link-btn"
            onClick={() => { void demoApi.exitDemo().catch(() => {}).finally(() => onExitDemo()) }}
            type="button"
          >
            <LogOut size={15} aria-hidden="true" />
            <span>Exit Demo</span>
          </button>
        </div>
      </div>

      {error && <p className="error-text" role="alert">{error}</p>}
      {notice && <p className="muted-text" role="status">{notice}</p>}
      {loading && <p className="muted-text">Loading demo workspace...</p>}

      {!loading && tab === 'overview' && summary && (
        <section aria-labelledby="demo-overview-title">
          <h2 id="demo-overview-title">Demo Business Overview</h2>
          <div className="kpi-grid">
            <article className="kpi-card">
              <span className="kpi-label">Demo Paid Revenue</span>
              <strong className="kpi-value">{formatInr(summary.orders.paid_orders_total_paise)}</strong>
              <span className="kpi-sub">{summary.orders.completed_orders} paid · {summary.orders.total_orders} total orders</span>
            </article>
            <article className="kpi-card">
              <span className="kpi-label">Demo Inventory Valuation</span>
              <strong className="kpi-value">{formatInr(summary.inventory.inventory_valuation_paise)}</strong>
              <span className="kpi-sub">{summary.inventory.total_products} products · {summary.inventory.low_stock_count} low-stock</span>
            </article>
            <article className="kpi-card">
              <span className="kpi-label">Demo Udhaar Outstanding</span>
              <strong className="kpi-value">{formatInr(summary.udhaar.total_outstanding_paise)}</strong>
              <span className="kpi-sub">{summary.udhaar.customers_count} customers · {summary.udhaar.overdue_customers_count} overdue</span>
            </article>
            <article className="kpi-card">
              <span className="kpi-label">Pending Supplier Approvals</span>
              <strong className="kpi-value">{summary.supplier_approvals.pending_supplier_approvals}</strong>
              <span className="kpi-sub">{summary.supplier_approvals.approved_supplier_reorders} approved</span>
            </article>
          </div>
          <div className="overview-panels">
            <div className="dashboard-panel">
              <div className="panel-header">
                <h3>Low-Stock Alerts ({products.filter((p) => p.is_low_stock).length})</h3>
                <button className="panel-link-btn" onClick={() => setTab('inventory')} type="button">Manage Inventory</button>
              </div>
              {products.filter((p) => p.is_low_stock).length === 0 ? (
                <p className="empty-state">All demo products are above threshold.</p>
              ) : (
                <ul className="compact-list">
                  {products.filter((p) => p.is_low_stock).map((p) => (
                    <li key={p.product_id}>
                      <span><strong>{p.name}</strong> ({p.sku})</span>
                      <span className="badge badge--warn">{p.stock_quantity} left (min {p.low_stock_threshold})</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="dashboard-panel">
              <div className="panel-header">
                <h3>Recent Demo Activity ({auditEvents.length})</h3>
                <button className="panel-link-btn" onClick={() => setTab('audit')} type="button">View Audit</button>
              </div>
              {auditEvents.length === 0 ? (
                <p className="empty-state">No demo activity recorded yet.</p>
              ) : (
                <ul className="compact-list">
                  {auditEvents.slice(0, 6).map((evt) => (
                    <li key={evt.id}>
                      <span><strong>{evt.action}</strong> ({evt.entity_type} #{evt.entity_id ?? '-'})</span>
                      <span className="muted-text">{new Date(evt.created_at).toLocaleTimeString()}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </section>
      )}

      {!loading && tab === 'inventory' && (
        <section aria-labelledby="demo-inv-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-inv-title">Demo Inventory</h2>
          <form
            className="dashboard-panel"
            onSubmit={(e) => {
              e.preventDefault()
              void runAction(async () => {
                await demoApi.createProduct({
                  name: prodName.trim(),
                  sku: prodSku.trim(),
                  unit_price: Number(prodPrice),
                  stock_quantity: Number(prodStock),
                  low_stock_threshold: Number(prodThreshold),
                  unit: prodUnit,
                  category: prodCategory.trim() || 'general',
                })
                setProdName('')
                setProdSku('')
                setProdAliases('')
              }, 'Demo product added.')
            }}
          >
            <h3>Add Demo Product</h3>
            <div className="toolbar">
              <input aria-label="Demo product name" onChange={(e) => setProdName(e.target.value)} placeholder="Product name" required value={prodName} />
              <input aria-label="Demo product SKU" onChange={(e) => setProdSku(e.target.value)} placeholder="SKU (e.g. DEMO-TEA-1)" required value={prodSku} />
              <input aria-label="Demo product price" onChange={(e) => setProdPrice(e.target.value)} placeholder="Selling price (INR)" required step="0.01" type="number" value={prodPrice} />
              <input aria-label="Demo product stock" onChange={(e) => setProdStock(e.target.value)} placeholder="Stock" required type="number" value={prodStock} />
              <input aria-label="Low stock threshold" onChange={(e) => setProdThreshold(e.target.value)} placeholder="Min stock" required type="number" value={prodThreshold} />
              <select aria-label="Demo product unit" onChange={(e) => setProdUnit(e.target.value)} value={prodUnit}>
                <option value="pack">pack</option>
                <option value="kg">kg</option>
                <option value="gram">gram</option>
                <option value="litre">litre</option>
                <option value="ml">ml</option>
                <option value="piece">piece</option>
                <option value="dozen">dozen</option>
              </select>
              <input aria-label="Category" onChange={(e) => setProdCategory(e.target.value)} placeholder="Category" value={prodCategory} />
              <input aria-label="Aliases" onChange={(e) => setProdAliases(e.target.value)} placeholder="Aliases (comma separated)" value={prodAliases} />
              <button className="dashboard-refresh-btn" disabled={busy} type="submit">Add Product</button>
            </div>
          </form>

          <div className="toolbar">
            <label className="search-box">
              <Search size={16} aria-hidden="true" />
              <input aria-label="Search demo products" onChange={(e) => setInvSearch(e.target.value)} placeholder="Search by name, SKU, category..." type="search" value={invSearch} />
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
              <input checked={invLowOnly} onChange={(e) => setInvLowOnly(e.target.checked)} type="checkbox" />
              <span>Low-stock only</span>
            </label>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>SKU</th>
                  <th>Category</th>
                  <th>Price</th>
                  <th>Stock</th>
                  <th>Threshold</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredProducts.map((p) => (
                  <tr key={p.product_id}>
                    <td><strong>{p.name}</strong></td>
                    <td>{p.sku}</td>
                    <td>{p.category}</td>
                    <td>
                      {editingProductId === p.product_id ? (
                        <input aria-label="Edit price" onChange={(e) => setEditPrice(e.target.value)} step="0.01" type="number" value={editPrice} />
                      ) : formatInr(Math.round(p.unit_price * 100))}
                    </td>
                    <td>
                      {editingProductId === p.product_id ? (
                        <input aria-label="Edit stock" onChange={(e) => setEditStock(e.target.value)} type="number" value={editStock} />
                      ) : `${p.stock_quantity} ${p.unit}`}
                    </td>
                    <td>
                      {editingProductId === p.product_id ? (
                        <input aria-label="Edit threshold" onChange={(e) => setEditThreshold(e.target.value)} type="number" value={editThreshold} />
                      ) : p.low_stock_threshold}
                    </td>
                    <td style={{ display: 'flex', gap: '0.4rem' }}>
                      {editingProductId === p.product_id ? (
                        <button
                          className="dashboard-refresh-btn"
                          onClick={() => void runAction(async () => {
                            await demoApi.updateProduct(p.product_id, {
                              unit_price: Number(editPrice),
                              stock_quantity: Number(editStock),
                              low_stock_threshold: Number(editThreshold),
                            })
                            setEditingProductId(null)
                          }, 'Demo product updated.')}
                          type="button"
                        >
                          Save
                        </button>
                      ) : (
                        <button
                          className="panel-link-btn"
                          onClick={() => {
                            setEditingProductId(p.product_id)
                            setEditPrice(String(p.unit_price))
                            setEditStock(String(p.stock_quantity))
                            setEditThreshold(String(p.low_stock_threshold))
                          }}
                          type="button"
                        >
                          Edit / Stock
                        </button>
                      )}
                      <button
                        className="panel-link-btn"
                        onClick={() => void runAction(async () => { await demoApi.deleteProduct(p.product_id) }, 'Demo product removed.')}
                        type="button"
                      >
                        <Trash2 size={14} aria-hidden="true" />
                        <span>Delete</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!loading && tab === 'orders' && (
        <section aria-labelledby="demo-orders-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-orders-title">Demo Orders</h2>
          <form
            className="dashboard-panel"
            onSubmit={(e) => {
              e.preventDefault()
              const valid = orderLines
                .filter((l) => l.product_id && Number(l.quantity) > 0)
                .map((l) => ({ product_id: Number(l.product_id), quantity: Number(l.quantity) }))
              if (valid.length === 0) {
                setError('Select at least one product and quantity.')
                return
              }
              void runAction(async () => {
                await demoApi.createOrder(valid)
                setOrderLines([{ product_id: '', quantity: '1' }])
              }, 'Demo order created and confirmed.')
            }}
          >
            <h3>Create Multi-Item Demo Order</h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
              {orderLines.map((line, idx) => (
                <div key={idx} className="toolbar">
                  <ProductAutocomplete
                    ariaLabel={`Order product ${idx + 1}`}
                    onChange={(pid) => setOrderLines((prev) => prev.map((it, i) => (i === idx ? { ...it, product_id: pid } : it)))}
                    products={products}
                    value={line.product_id}
                  />
                  <input
                    aria-label={`Order quantity ${idx + 1}`}
                    min="1"
                    onChange={(e) => setOrderLines((prev) => prev.map((it, i) => (i === idx ? { ...it, quantity: e.target.value } : it)))}
                    type="number"
                    value={line.quantity}
                  />
                </div>
              ))}
              <div className="toolbar">
                <button className="panel-link-btn" onClick={() => setOrderLines((prev) => [...prev, { product_id: '', quantity: '1' }])} type="button">
                  <Plus size={14} aria-hidden="true" />
                  <span>Add Item</span>
                </button>
                <button className="dashboard-refresh-btn" disabled={busy} type="submit">Create &amp; Confirm Order</button>
              </div>
            </div>
          </form>

          <div className="toolbar">
            <label className="search-box">
              <Search size={16} aria-hidden="true" />
              <input aria-label="Search demo orders" onChange={(e) => setOrderSearch(e.target.value)} placeholder="Search by order ID or item..." type="search" value={orderSearch} />
            </label>
            <select aria-label="Filter demo orders" onChange={(e) => setOrderFilter(e.target.value)} value={orderFilter}>
              <option value="all">All statuses</option>
              <option value="draft">Draft</option>
              <option value="confirmed">Confirmed</option>
              <option value="paid">Paid</option>
              <option value="cancelled">Cancelled</option>
            </select>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Order ID</th>
                  <th>Status</th>
                  <th>Items</th>
                  <th>Total</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredOrders.map((o) => (
                  <tr key={o.order_id}>
                    <td>#{o.order_id}</td>
                    <td>{o.status}</td>
                    <td>{o.items.map((i) => `${i.quantity}x ${i.product_name}`).join(', ')}</td>
                    <td>{formatInr(o.total_paise)}</td>
                    <td style={{ display: 'flex', gap: '0.4rem' }}>
                      <button className="panel-link-btn" onClick={() => setExpandedOrderId(expandedOrderId === o.order_id ? null : o.order_id)} type="button">
                        {expandedOrderId === o.order_id ? 'Hide' : 'Details'}
                      </button>
                      {o.status === 'confirmed' && !o.payment && demoApi.cancelOrder && (
                        <button
                          className="panel-link-btn"
                          onClick={() => void runAction(async () => { await demoApi.cancelOrder!(o.order_id) }, 'Demo order cancelled and stock released.')}
                          type="button"
                        >
                          Cancel
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {expandedOrderId !== null && (() => {
            const ord = orders.find((o) => o.order_id === expandedOrderId)
            if (!ord) return null
            return (
              <div className="dashboard-panel detail-card">
                <h3>Demo Order #{ord.order_id} ({ord.status})</h3>
                <p className="muted-text">Total: {formatInr(ord.total_paise)} · Created: {new Date(ord.created_at).toLocaleString()}</p>
              </div>
            )
          })()}
        </section>
      )}

      {!loading && tab === 'customers' && (
        <section aria-labelledby="demo-cust-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-cust-title">Demo Customers</h2>
          <form
            className="dashboard-panel"
            onSubmit={(e) => {
              e.preventDefault()
              void runAction(async () => {
                await demoApi.createCustomer({
                  name: custName.trim(),
                  phone: custPhone.trim(),
                  credit_limit_paise: Math.round(Number(custLimit || '0') * 100),
                })
                setCustName('')
                setCustPhone('')
              }, 'Demo customer added.')
            }}
          >
            <h3>Add Demo Customer</h3>
            <div className="toolbar">
              <input aria-label="Demo customer name" onChange={(e) => setCustName(e.target.value)} placeholder="Customer name" required value={custName} />
              <input aria-label="Demo customer phone" onChange={(e) => setCustPhone(e.target.value)} placeholder="Phone" value={custPhone} />
              <input aria-label="Demo credit limit" onChange={(e) => setCustLimit(e.target.value)} placeholder="Credit limit (INR)" type="number" value={custLimit} />
              <button className="dashboard-refresh-btn" disabled={busy} type="submit">Add Customer</button>
            </div>
          </form>

          <div className="toolbar">
            <label className="search-box">
              <Search size={16} aria-hidden="true" />
              <input aria-label="Search demo customers" onChange={(e) => setCustSearch(e.target.value)} placeholder="Search customers..." type="search" value={custSearch} />
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
              <input checked={custOverdueOnly} onChange={(e) => setCustOverdueOnly(e.target.checked)} type="checkbox" />
              <span>Overdue only</span>
            </label>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Phone</th>
                  <th>Credit Limit</th>
                  <th>Outstanding</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredCustomers.map((c) => (
                  <tr key={c.customer_id}>
                    <td>
                      {editingCustomerId === c.customer_id ? (
                        <input aria-label="Edit customer name" onChange={(e) => setEditCustName(e.target.value)} value={editCustName} />
                      ) : <strong>{c.name}</strong>}
                    </td>
                    <td>
                      {editingCustomerId === c.customer_id ? (
                        <input aria-label="Edit customer phone" onChange={(e) => setEditCustPhone(e.target.value)} value={editCustPhone} />
                      ) : (c.phone || '-')}
                    </td>
                    <td>
                      {editingCustomerId === c.customer_id ? (
                        <input aria-label="Edit customer limit" onChange={(e) => setEditCustLimit(e.target.value)} type="number" value={editCustLimit} />
                      ) : formatInr(c.credit_limit_paise)}
                    </td>
                    <td>{formatInr(c.outstanding_paise)}</td>
                    <td>{c.is_overdue ? 'Overdue' : 'Active'}</td>
                    <td>
                      {editingCustomerId === c.customer_id && demoApi.updateCustomer ? (
                        <button
                          className="dashboard-refresh-btn"
                          onClick={() => void runAction(async () => {
                            await demoApi.updateCustomer!(c.customer_id, {
                              name: editCustName.trim(),
                              phone: editCustPhone.trim(),
                              credit_limit_paise: Math.round(Number(editCustLimit || '0') * 100),
                            })
                            setEditingCustomerId(null)
                          }, 'Demo customer updated.')}
                          type="button"
                        >
                          Save
                        </button>
                      ) : (
                        <div style={{ display: 'flex', gap: '0.4rem' }}>
                        <button className="panel-link-btn" onClick={() => setSelectedCustomerId(c.customer_id)} type="button">Profile</button>
                        <button
                          className="panel-link-btn"
                          onClick={() => {
                            setEditingCustomerId(c.customer_id)
                            setEditCustName(c.name)
                            setEditCustPhone(c.phone)
                            setEditCustLimit(String(c.credit_limit_paise / 100))
                          }}
                          type="button"
                        >
                          Edit
                        </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {(() => {
            const detail = customers.find((c) => c.customer_id === selectedCustomerId) ?? customers[0] ?? null
            if (!detail) return null
            const custEntries = ledger.filter((e) => e.customer_id === detail.customer_id)
            return (
              <div className="dashboard-panel detail-card">
                <div className="panel-header">
                  <h3>Customer Profile: {detail.name}</h3>
                  <span className={detail.is_overdue ? 'badge badge--cancelled' : 'badge badge--paid'}>
                    {detail.is_overdue ? 'Overdue' : 'Active'}
                  </span>
                </div>
                <p className="muted-text">
                  Phone: {detail.phone || '-'} · Credit Limit: {formatInr(detail.credit_limit_paise)} · Outstanding: <strong>{formatInr(detail.outstanding_paise)}</strong>
                </p>
                {custEntries.length === 0 ? (
                  <p className="empty-state">No ledger entries for this customer yet.</p>
                ) : (
                  <ul className="compact-list">
                    {custEntries.slice(0, 5).map((e) => (
                      <li key={e.entry_id}>
                        <span><strong>{e.entry_type.toUpperCase()}</strong> · {formatInr(e.amount_paise)} ({e.status})</span>
                        <span className="muted-text">Bal: {formatInr(e.balance_after_paise)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )
          })()}
        </section>
      )}

      {!loading && tab === 'billing' && (
        <section aria-labelledby="demo-billing-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-billing-title">Demo Billing &amp; Simulated Payments</h2>
          <BillingAnalytics billing={billing} summary={summary} />
          {activePayment && (
            <div className="dashboard-panel detail-card">
              <h3>SIMULATED DEMO PAYMENT — NO REAL MONEY</h3>
              <p className="muted-text">Order #{activePayment.order_id} · Amount: {formatInr(activePayment.amount_paise)} · Ref: {activePayment.simulated_reference}</p>
              <div className="toolbar">
                <button
                  className="dashboard-refresh-btn"
                  onClick={() => void runAction(async () => {
                    await demoApi.completeSimulatedPayment(activePayment.id, activePayment.order_id, 'success', activePayment.simulation_action_token!)
                    setActivePayment(null)
                  }, 'Simulated payment marked PAID_SIMULATED and demo invoice issued.')}
                  type="button"
                >
                  Simulate Payment Success (PAID_SIMULATED)
                </button>
                <button
                  className="panel-link-btn"
                  onClick={() => void runAction(async () => {
                    await demoApi.completeSimulatedPayment(activePayment.id, activePayment.order_id, 'failure', activePayment.simulation_action_token!)
                    setActivePayment(null)
                  }, 'Simulated payment marked PAYMENT_FAILED.')}
                  type="button"
                >
                  Simulate Payment Failure
                </button>
              </div>
            </div>
          )}

          <div className="dashboard-panel">
            <h3>Confirmed Orders Ready for Simulated Payment</h3>
            {orders.filter((o) => o.status === 'confirmed').length === 0 ? (
              <p className="empty-state">No confirmed unpaid demo orders. Create one in Orders or Demo Chat.</p>
            ) : (
              <ul className="compact-list">
                {orders.filter((o) => o.status === 'confirmed').map((o) => (
                  <li key={o.order_id}>
                    <span>Order #{o.order_id} · {formatInr(o.total_paise)}</span>
                    <button
                      className="dashboard-refresh-btn"
                      onClick={() => void runAction(async () => { setActivePayment(await demoApi.createSimulatedPayment(o.order_id)) })}
                      type="button"
                    >
                      Simulate UPI Payment
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Payment ID</th>
                  <th>Order ID</th>
                  <th>Reference</th>
                  <th>Amount</th>
                  <th>Status</th>
                  <th>Invoice</th>
                </tr>
              </thead>
              <tbody>
                {billing.map((b) => (
                  <tr key={b.payment_id}>
                    <td>#{b.payment_id}</td>
                    <td>#{b.order_id}</td>
                    <td>{b.simulated_reference} (SIMULATED)</td>
                    <td>{formatInr(b.amount_paise)}</td>
                    <td>{b.status}</td>
                    <td>
                      {b.invoice_number && demoApi.downloadInvoicePdf ? (
                        <button
                          className="panel-link-btn"
                          onClick={() => void handleDownloadInvoice(b.order_id)}
                          type="button"
                        >
                          <FileDown size={14} aria-hidden="true" />
                          <span>{b.invoice_number}</span>
                        </button>
                      ) : (b.invoice_number ?? '-')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!loading && tab === 'ledger' && (
        <section aria-labelledby="demo-ledger-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-ledger-title">Demo Udhaar &amp; Credit Ledger</h2>
          <form
            className="dashboard-panel"
            onSubmit={(e) => {
              e.preventDefault()
              const cid = Number(ledgerCustId)
              const paise = Math.round(Number(ledgerAmount || '0') * 100)
              if (!cid || paise <= 0) {
                setError('Select a customer and positive INR amount.')
                return
              }
              void runAction(async () => {
                if (ledgerType === 'debit' && demoApi.recordCredit) {
                  await demoApi.recordCredit({ customer_id: cid, amount_paise: paise, due_date: ledgerDueDate || undefined, idempotency_key: makeKey('demo-cred'), notes: ledgerNotes })
                } else if (ledgerType === 'repayment' && demoApi.recordRepayment) {
                  await demoApi.recordRepayment({ customer_id: cid, amount_paise: paise, repayment_method: ledgerMethod, idempotency_key: makeKey('demo-rep'), notes: ledgerNotes })
                }
                setLedgerAmount('')
                setLedgerNotes('')
              }, 'Demo ledger entry recorded.')
            }}
          >
            <h3>Record Demo Credit / Repayment</h3>
            <div className="toolbar">
              <select aria-label="Ledger customer" onChange={(e) => setLedgerCustId(e.target.value)} value={ledgerCustId}>
                <option value="">Select customer...</option>
                {customers.map((c) => (
                  <option key={c.customer_id} value={String(c.customer_id)}>
                    {c.name} (Due: {formatInr(c.outstanding_paise)} / Limit: {formatInr(c.credit_limit_paise)})
                  </option>
                ))}
              </select>
              <select aria-label="Ledger entry type" onChange={(e) => setLedgerType(e.target.value as 'debit' | 'repayment')} value={ledgerType}>
                <option value="debit">Credit (Udhaar Debit)</option>
                <option value="repayment">Repayment</option>
              </select>
              <input aria-label="Ledger amount INR" onChange={(e) => setLedgerAmount(e.target.value)} placeholder="Amount (INR)" step="0.01" type="number" value={ledgerAmount} />
              {ledgerType === 'debit' ? (
                <input aria-label="Due date" onChange={(e) => setLedgerDueDate(e.target.value)} type="date" value={ledgerDueDate} />
              ) : (
                <select aria-label="Repayment method" onChange={(e) => setLedgerMethod(e.target.value)} value={ledgerMethod}>
                  <option value="cash">Cash</option>
                  <option value="upi">UPI (Simulated)</option>
                  <option value="bank">Bank</option>
                </select>
              )}
              <input aria-label="Ledger notes" onChange={(e) => setLedgerNotes(e.target.value)} placeholder="Notes" value={ledgerNotes} />
              <button className="dashboard-refresh-btn" disabled={busy} type="submit">Record Entry</button>
            </div>
          </form>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Entry</th>
                  <th>Customer</th>
                  <th>Type</th>
                  <th>Amount</th>
                  <th>Balance After</th>
                  <th>Status</th>
                  <th>Due / Method</th>
                </tr>
              </thead>
              <tbody>
                {ledger.map((e) => (
                  <tr key={e.entry_id}>
                    <td>#{e.entry_id}</td>
                    <td>{e.customer_name ?? `#${e.customer_id}`}</td>
                    <td>{e.entry_type}</td>
                    <td>{formatInr(e.amount_paise)}</td>
                    <td>{formatInr(e.balance_after_paise)}</td>
                    <td>{e.status}</td>
                    <td>{e.due_date ?? e.repayment_method ?? '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!loading && tab === 'agent-activity' && (
        <section aria-labelledby="demo-agent-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-agent-title">Demo Agent Activity</h2>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Operation</th>
                  <th>Source</th>
                  <th>Status</th>
                  <th>Duration</th>
                  <th>Started</th>
                  <th>Inspect</th>
                </tr>
              </thead>
              <tbody>
                {agentRuns.map((r) => (
                  <tr key={r.run_id}>
                    <td><strong>{r.operation_name}</strong></td>
                    <td>{r.trigger_source}</td>
                    <td>{r.status}</td>
                    <td>{r.duration_ms !== null ? `${r.duration_ms} ms` : '-'}</td>
                    <td>{new Date(r.started_at).toLocaleString()}</td>
                    <td>
                      {demoApi.getAgentRun && (
                        <button
                          className="panel-link-btn"
                          onClick={() => void demoApi.getAgentRun!(r.run_id).then(setSelectedRun)}
                          type="button"
                        >
                          Steps ({r.step_count ?? 0})
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {selectedRun && (
            <div className="dashboard-panel detail-card">
              <h3>Run: {selectedRun.operation_name} ({selectedRun.status})</h3>
              <ul className="compact-list">
                {selectedRun.steps.map((s) => (
                  <li key={s.step_id}>
                    <span><strong>#{s.step_seq} {s.step_name}</strong> ({s.component}) — {s.status}</span>
                    <span className="muted-text">{s.error_summary ?? JSON.stringify(s.summary)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      {!loading && tab === 'approvals' && (
        <section aria-labelledby="demo-approvals-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-approvals-title">Demo Supplier Reorder Approvals</h2>
          <div className="overview-panels">
            <div className="dashboard-panel">
              <h3>Low-Stock Recommendations ({recommendations.length})</h3>
              {recommendations.length === 0 ? (
                <p className="empty-state">No demo products below low-stock threshold.</p>
              ) : (
                <ul className="compact-list">
                  {recommendations.map((rec) => (
                    <li key={rec.product_id}>
                      <span><strong>{rec.product_name}</strong> · Stock {rec.stock_quantity}/{rec.low_stock_threshold} · Rec qty {rec.recommended_qty}</span>
                      <div style={{ display: 'flex', gap: '0.4rem' }}>
                        <input
                          aria-label={`Supplier for ${rec.product_name}`}
                          onChange={(e) => setSupplierByProduct((prev) => ({ ...prev, [rec.product_id]: e.target.value }))}
                          value={supplierByProduct[rec.product_id] ?? 'Demo Wholesale'}
                        />
                        {demoApi.createApprovalDraft && (
                          <button
                            className="dashboard-refresh-btn"
                            onClick={() => void runAction(async () => {
                              await demoApi.createApprovalDraft!({
                                product_id: rec.product_id,
                                supplier_name: supplierByProduct[rec.product_id] ?? 'Demo Wholesale',
                                recommended_qty: rec.recommended_qty,
                                estimated_unit_cost_paise: rec.estimated_unit_cost_paise,
                                idempotency_key: makeKey('demo-app'),
                              })
                            }, 'Reorder draft created.')}
                            type="button"
                          >
                            Create Draft
                          </button>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="dashboard-panel">
              <h3>Reorder Approval Queue ({reorders.length})</h3>
              {reorders.length === 0 ? (
                <p className="empty-state">No reorder drafts yet.</p>
              ) : (
                <ul className="compact-list">
                  {reorders.map((r) => (
                    <li key={r.reorder_id}>
                      <span><strong>#{r.reorder_id} {r.product_name_snapshot}</strong> ({r.recommended_qty} units · {r.supplier_name}) · <em>{r.status}</em></span>
                      {r.status === 'pending_approval' && demoApi.decideApproval && (
                        <div style={{ display: 'flex', gap: '0.4rem' }}>
                          <button
                            className="dashboard-refresh-btn"
                            onClick={() => void runAction(async () => { await demoApi.decideApproval!(r.reorder_id, 'approved') }, 'Reorder approved.')}
                            type="button"
                          >
                            Approve
                          </button>
                          <button
                            className="panel-link-btn"
                            onClick={() => void runAction(async () => { await demoApi.decideApproval!(r.reorder_id, 'rejected') }, 'Reorder rejected.')}
                            type="button"
                          >
                            Reject
                          </button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </section>
      )}

      {!loading && tab === 'audit' && (
        <section aria-labelledby="demo-audit-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-audit-title">Demo Audit Log</h2>
          <label className="search-box">
            <Search size={16} aria-hidden="true" />
            <input aria-label="Search demo audit" onChange={(e) => setAuditSearch(e.target.value)} placeholder="Search demo audit events..." type="search" value={auditSearch} />
          </label>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Action</th>
                  <th>Entity</th>
                  <th>Details</th>
                  <th>Timestamp</th>
                </tr>
              </thead>
              <tbody>
                {filteredAudit.map((e) => (
                  <tr key={e.id}>
                    <td>#{e.id}</td>
                    <td>{e.action}</td>
                    <td>{e.entity_type} #{e.entity_id ?? '-'}</td>
                    <td>{JSON.stringify(e.summary)}</td>
                    <td>{new Date(e.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!loading && tab === 'demo-chat' && (
        <section aria-labelledby="demo-chat-title" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <h2 id="demo-chat-title">Demo Customer Order Chat (Hindi / Hinglish / English)</h2>
          <form
            className="dashboard-panel"
            onSubmit={(e) => {
              e.preventDefault()
              if (!demoApi.createChatDraft) return
              void runAction(async () => {
                const res = await demoApi.createChatDraft!(chatText, makeKey('demo-chat'))
                setChatDraft(res)
              })
            }}
          >
            <p className="muted-text">Matches products against demo inventory, calculates server-side integer-paise totals, and requires explicit confirmation.</p>
            <div className="toolbar">
              <input
                aria-label="Demo customer order message"
                onChange={(e) => setChatText(e.target.value)}
                placeholder="e.g. 2 kg Basmati Rice aur 3 pack Masala Chai"
                required
                style={{ flex: 1 }}
                value={chatText}
              />
              <button
                className="panel-link-btn"
                disabled={busy}
                onClick={() => setChatText('2 Maggi aur 1 Parle-G')}
                type="button"
              >
                Try sample order
              </button>
              <button className="dashboard-refresh-btn" disabled={busy} type="submit">Parse &amp; Draft</button>
            </div>
          </form>
          {chatDraft && (
            <div className="dashboard-panel detail-card">
              <h3>{chatDraft.status === 'draft' ? 'Demo Order Draft Ready' : 'Clarification Needed'}</h3>
              <p>{chatDraft.message}</p>
              {chatDraft.order && (
                <>
                  <p>Order #{chatDraft.order.order_id} · Total: <strong>{formatInr(chatDraft.order.total_paise)}</strong></p>
                  {chatDraft.order.status === 'draft' && demoApi.confirmChatOrder && (
                    <button
                      className="dashboard-refresh-btn"
                      onClick={() => void runAction(async () => {
                        const confirmed = await demoApi.confirmChatOrder!(chatDraft.order!.order_id)
                        setChatDraft({ status: 'confirmed', order: confirmed, message: 'Demo order confirmed!' })
                      }, 'Demo chat order confirmed.')}
                      type="button"
                    >
                      Confirm Demo Order
                    </button>
                  )}
                </>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
