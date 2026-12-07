import { useMemo, useState } from 'react'
import type { BusinessSummaryResponse, DashboardBillingRecord } from '../types/dashboard'

interface BillingAnalyticsProps {
  billing: DashboardBillingRecord[]
  summary: BusinessSummaryResponse | null
}

function formatInr(paise: number): string {
  const rupees = Math.floor(paise / 100).toLocaleString('en-IN')
  const cents = String(paise % 100).padStart(2, '0')
  return `₹${rupees}.${cents}`
}

function formatShortInr(paise: number): string {
  const rs = paise / 100
  if (rs >= 100000) return `₹${(rs / 100000).toFixed(1)}L`
  if (rs >= 1000) return `₹${(rs / 1000).toFixed(1)}k`
  return `₹${Math.round(rs)}`
}

export function BillingAnalytics({ billing, summary }: BillingAnalyticsProps) {
  const [range, setRange] = useState<'7d' | '30d' | 'all'>('30d')
  const [nowMs] = useState(() => Date.now())

  const filteredBilling = useMemo(() => {
    if (range === 'all') return billing
    const days = range === '7d' ? 7 : 30
    const cutoff = nowMs - days * 86_400_000
    return billing.filter((b) => new Date(b.created_at).getTime() >= cutoff)
  }, [billing, range, nowMs])

  const metrics = useMemo(() => {
    let totalRevenuePaise = 0
    let paidInvoices = 0
    let pendingInvoices = 0
    let failedPayments = 0
    let pendingAmountPaise = 0

    for (const row of filteredBilling) {
      if (row.status === 'PAID_SIMULATED') {
        totalRevenuePaise += row.amount_paise
        paidInvoices += 1
      } else if (row.status === 'PENDING') {
        pendingInvoices += 1
        pendingAmountPaise += row.amount_paise
      } else if (row.status === 'PAYMENT_FAILED') {
        failedPayments += 1
      }
    }
    return { totalRevenuePaise, paidInvoices, pendingInvoices, failedPayments, pendingAmountPaise }
  }, [filteredBilling])

  const dailySeries = useMemo(() => {
    const map = new Map<string, { date: string; paidPaise: number; count: number }>()
    for (const row of filteredBilling) {
      const day = row.created_at.slice(0, 10)
      const prev = map.get(day) ?? { date: day, paidPaise: 0, count: 0 }
      prev.count += 1
      if (row.status === 'PAID_SIMULATED') {
        prev.paidPaise += row.amount_paise
      }
      map.set(day, prev)
    }
    if (map.size === 0 && summary?.daily_breakdown?.length) {
      return [...summary.daily_breakdown]
        .reverse()
        .map((d) => ({ date: d.date, paidPaise: d.paid_total_paise, count: d.order_count }))
    }
    return [...map.values()].sort((a, b) => a.date.localeCompare(b.date)).slice(-10)
  }, [filteredBilling, summary])

  const monthlySeries = useMemo(() => {
    const map = new Map<string, number>()
    for (const row of filteredBilling) {
      if (row.status === 'PAID_SIMULATED') {
        const month = row.created_at.slice(0, 7)
        map.set(month, (map.get(month) ?? 0) + row.amount_paise)
      }
    }
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]))
  }, [filteredBilling])

  const maxDailyPaise = Math.max(1, ...dailySeries.map((d) => d.paidPaise))
  const totalStatusCount = Math.max(
    1,
    metrics.paidInvoices + metrics.pendingInvoices + metrics.failedPayments,
  )

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
      <div className="toolbar" style={{ justifyContent: 'space-between' }}>
        <div>
          <h3 style={{ margin: 0 }}>Billing &amp; Revenue Analytics</h3>
          <p className="muted-text" style={{ margin: '0.2rem 0 0' }}>
            Computed strictly from persisted database records (simulated demo payments only).
          </p>
        </div>
        <div className="toolbar" style={{ margin: 0 }}>
          {(['7d', '30d', 'all'] as const).map((r) => (
            <button
              key={r}
              className={range === r ? 'dashboard-refresh-btn' : 'panel-link-btn'}
              onClick={() => setRange(r)}
              type="button"
            >
              {r === '7d' ? 'Last 7 days' : r === '30d' ? 'Last 30 days' : 'All time'}
            </button>
          ))}
        </div>
      </div>

      <div className="kpi-grid">
        <article className="kpi-card">
          <span className="kpi-label">Total Simulated Revenue</span>
          <strong className="kpi-value">{formatInr(metrics.totalRevenuePaise)}</strong>
          <span className="kpi-sub">{metrics.paidInvoices} paid transaction(s)</span>
        </article>
        <article className="kpi-card">
          <span className="kpi-label">Pending Payments</span>
          <strong className="kpi-value">{formatInr(metrics.pendingAmountPaise)}</strong>
          <span className="kpi-sub">{metrics.pendingInvoices} pending session(s)</span>
        </article>
        <article className="kpi-card">
          <span className="kpi-label">Failed Payments</span>
          <strong className="kpi-value">{metrics.failedPayments}</strong>
          <span className="kpi-sub">Rejected or failed attempts</span>
        </article>
        <article className="kpi-card">
          <span className="kpi-label">Monthly Revenue ({monthlySeries[monthlySeries.length - 1]?.[0] ?? 'Current'})</span>
          <strong className="kpi-value">{formatInr(monthlySeries[monthlySeries.length - 1]?.[1] ?? 0)}</strong>
          <span className="kpi-sub">{monthlySeries.length} active month(s)</span>
        </article>
      </div>

      <div className="chart-grid">
        <div className="chart-card">
          <div className="panel-header">
            <h4>Daily Sales &amp; Revenue Trend</h4>
            <span className="muted-text">INR (Paise-exact)</span>
          </div>
          {dailySeries.length === 0 ? (
            <p className="empty-state">No sales records in this date range.</p>
          ) : (
            <div className="chart-bars" role="img" aria-label="Daily sales bar chart">
              {dailySeries.map((d) => {
                const pct = Math.max(6, Math.round((d.paidPaise / maxDailyPaise) * 100))
                return (
                  <div className="chart-bar-col" key={d.date}>
                    <span className="chart-bar-val">{formatShortInr(d.paidPaise)}</span>
                    <div className="chart-bar-track">
                      <div className="chart-bar-fill" style={{ height: `${pct}%` }} title={`${d.date}: ${formatInr(d.paidPaise)}`} />
                    </div>
                    <span className="chart-bar-label">{d.date.slice(5)}</span>
                  </div>
                )
              })}
            </div>
          )}
        </div>

        <div className="chart-card">
          <div className="panel-header">
            <h4>Payment Status Breakdown</h4>
            <span className="muted-text">{filteredBilling.length} total</span>
          </div>
          {filteredBilling.length === 0 ? (
            <p className="empty-state">No payment records in this date range.</p>
          ) : (
            <div className="status-bars">
              <div className="status-bar-row">
                <div className="status-bar-head">
                  <span>Paid (PAID_SIMULATED)</span>
                  <strong>{metrics.paidInvoices}</strong>
                </div>
                <div className="status-bar-track">
                  <div className="status-bar-fill status-bar-fill--paid" style={{ width: `${Math.round((metrics.paidInvoices / totalStatusCount) * 100)}%` }} />
                </div>
              </div>
              <div className="status-bar-row">
                <div className="status-bar-head">
                  <span>Pending (PENDING)</span>
                  <strong>{metrics.pendingInvoices}</strong>
                </div>
                <div className="status-bar-track">
                  <div className="status-bar-fill status-bar-fill--pending" style={{ width: `${Math.round((metrics.pendingInvoices / totalStatusCount) * 100)}%` }} />
                </div>
              </div>
              <div className="status-bar-row">
                <div className="status-bar-head">
                  <span>Failed (PAYMENT_FAILED)</span>
                  <strong>{metrics.failedPayments}</strong>
                </div>
                <div className="status-bar-track">
                  <div className="status-bar-fill status-bar-fill--failed" style={{ width: `${Math.round((metrics.failedPayments / totalStatusCount) * 100)}%` }} />
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
