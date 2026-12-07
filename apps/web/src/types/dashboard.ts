export type DashboardSection =
  | 'overview'
  | 'orders'
  | 'inventory'
  | 'customers'
  | 'billing'
  | 'ledger'
  | 'agent-activity'
  | 'approvals'
  | 'audit'

export interface DashboardSummary {
  total_orders: number
  completed_orders: number
  pending_orders: number
  draft_orders: number
  confirmed_orders: number
  cancelled_orders: number
  total_products: number
  low_stock_count: number
  paid_simulated_count: number
  pending_payment_count: number
  failed_payment_count: number
  expired_payment_count: number
  paid_simulated_total_paise: number
  invoices_count: number
  pending_approvals_count: number
  audit_events_count: number
  capabilities: {
    customers_table_available: boolean
    ledger_implemented: boolean
    agent_traces_implemented: boolean
    supplier_approvals_implemented: boolean
  }
}

export interface DashboardOrderItem {
  product_id: number
  product_name: string
  unit: string | null
  quantity: number
  unit_price_paise: number
  line_total_paise: number
}

export interface DashboardOrder {
  order_id: number
  status: 'draft' | 'confirmed' | 'paid' | 'cancelled'
  total_paise: number
  customer_label: string
  created_at: string
  updated_at: string
  items: DashboardOrderItem[]
}

export interface DashboardBillingRecord {
  payment_id: number
  order_id: number
  amount_paise: number
  status: 'PENDING' | 'PAID_SIMULATED' | 'PAYMENT_FAILED' | 'EXPIRED'
  simulated_reference: string
  created_at: string
  expires_at: string
  decided_at: string | null
  order_status: string
  order_total_paise: number
  invoice_id: number | null
  invoice_number: string | null
  invoice_created_at: string | null
}

export interface DashboardAuditEvent {
  id: number
  actor_type: string
  actor_id: string
  action: string
  entity_type: string
  entity_id: string | null
  summary: Record<string, unknown>
  request_id: string
  created_at: string
}

export interface OwnerDashboardApi {
  getSummary(): Promise<DashboardSummary>
  listOrders(status?: string): Promise<{ orders: DashboardOrder[]; total: number }>
  listBilling(status?: string): Promise<{ payments: DashboardBillingRecord[]; total: number }>
  listAuditEvents(entityType?: string): Promise<{ events: DashboardAuditEvent[]; total: number }>
}
