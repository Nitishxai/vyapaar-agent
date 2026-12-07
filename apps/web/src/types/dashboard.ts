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

export interface AgentStep {
  step_id: number
  run_id: string
  step_seq: number
  step_name: string
  component: string
  status: 'running' | 'completed' | 'failed'
  summary: Record<string, unknown>
  error_code: string | null
  error_summary: string | null
  started_at: string
  completed_at: string | null
  duration_ms: number | null
}

export interface AgentRunSummary {
  run_id: string
  correlation_id: string
  trigger_source: string
  operation_name: string
  actor_type: string
  actor_id: string
  status: 'running' | 'completed' | 'failed'
  error_code: string | null
  error_summary: string | null
  started_at: string
  completed_at: string | null
  duration_ms: number | null
  step_count?: number
}

export interface AgentRunDetail extends AgentRunSummary {
  steps: AgentStep[]
}

export interface AgentStreamEvent {
  event_seq: number
  event_type: string
  run_id: string | null
  step_id: number | null
  entity_type: string | null
  entity_id: string | null
  payload: Record<string, unknown>
  created_at: string
}

export interface SupplierReorderRecommendation {
  product_id: number
  product_name: string
  sku: string
  unit: string
  stock_quantity: number
  low_stock_threshold: number
  recommended_qty: number
  estimated_unit_cost_paise: number
  estimated_total_paise: number
}

export interface SupplierReorder {
  reorder_id: number
  product_id: number
  product_name_snapshot: string
  sku_snapshot: string
  supplier_name: string
  current_stock_snapshot: number
  low_stock_threshold_snapshot: number
  recommended_qty: number
  estimated_unit_cost_paise: number
  estimated_total_paise: number
  status: 'pending_approval' | 'approved' | 'rejected' | 'expired'
  idempotency_key: string
  notes: string
  expires_at: string
  decided_by: string | null
  decision_note: string | null
  decided_at: string | null
  created_at: string
  updated_at: string
}

export interface UdhaarCustomer {
  customer_id: number
  name: string
  phone: string
  credit_limit_paise: number
  outstanding_paise: number
  is_active: boolean
  is_overdue: boolean
  overdue_entries_count: number
  notes: string
  created_at: string
  updated_at: string
}

export interface UdhaarLedgerEntry {
  entry_id: number
  customer_id: number
  customer_name: string | null
  order_id: number | null
  entry_type: 'debit' | 'repayment' | 'adjustment'
  amount_paise: number
  balance_after_paise: number
  due_date: string | null
  repayment_method: string | null
  status: 'open' | 'settled' | 'reconciled'
  idempotency_key: string
  approved_by: string
  notes: string
  created_at: string
}

export interface BusinessSummaryResponse {
  date_utc: string
  generated_at: string
  orders: {
    total_orders: number
    draft_orders: number
    confirmed_orders: number
    completed_orders: number
    cancelled_orders: number
    paid_orders_total_paise: number
    today_orders: number
    today_paid_total_paise: number
  }
  payments: {
    paid_simulated_count: number
    paid_simulated_total_paise: number
    pending_payment_count: number
    failed_payment_count: number
  }
  inventory: {
    total_products: number
    low_stock_count: number
    inventory_valuation_paise: number
  }
  supplier_approvals: {
    pending_supplier_approvals: number
    approved_supplier_reorders: number
  }
  udhaar: {
    customers_count: number
    total_outstanding_paise: number
    overdue_customers_count: number
  }
  daily_breakdown: Array<{
    date: string
    order_count: number
    paid_count: number
    paid_total_paise: number
  }>
}

export interface BusinessSummaryExplainResponse {
  summary: BusinessSummaryResponse
  explanation: {
    available: boolean
    model: string
    narrative: string | null
    reason: string | null
  }
}

export interface OwnerDashboardApi {
  getSummary(): Promise<DashboardSummary>
  listOrders(status?: string): Promise<{ orders: DashboardOrder[]; total: number }>
  listBilling(status?: string): Promise<{ payments: DashboardBillingRecord[]; total: number }>
  listAuditEvents(entityType?: string): Promise<{ events: DashboardAuditEvent[]; total: number }>
  listAgentRuns?(limit?: number): Promise<{ runs: AgentRunSummary[]; count: number }>
  getAgentRun?(runId: string): Promise<AgentRunDetail>
  listApprovals?(): Promise<{ recommendations: SupplierReorderRecommendation[]; reorders: SupplierReorder[]; total: number }>
  createApprovalDraft?(input: {
    product_id: number
    supplier_name: string
    recommended_qty: number
    estimated_unit_cost_paise: number
    idempotency_key: string
    notes?: string
  }): Promise<SupplierReorder>
  decideApproval?(reorderId: number, decision: 'approved' | 'rejected', decisionNote?: string): Promise<SupplierReorder>
  listCustomers?(overdueOnly?: boolean): Promise<{ customers: UdhaarCustomer[]; total: number }>
  createCustomer?(input: { name: string; phone?: string; credit_limit_paise: number; notes?: string }): Promise<UdhaarCustomer>
  listLedger?(customerId?: number): Promise<{ entries: UdhaarLedgerEntry[]; total: number }>
  recordCredit?(input: { customer_id: number; amount_paise: number; due_date?: string; order_id?: number; idempotency_key: string; notes?: string }): Promise<UdhaarLedgerEntry>
  recordRepayment?(input: { customer_id: number; amount_paise: number; repayment_method?: string; order_id?: number; idempotency_key: string; notes?: string }): Promise<UdhaarLedgerEntry>
  getBusinessSummary?(): Promise<BusinessSummaryResponse>
  explainBusinessSummary?(): Promise<BusinessSummaryExplainResponse>
}
