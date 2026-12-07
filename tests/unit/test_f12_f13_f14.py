from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from apps.api.payment_api import create_payment_api
from apps.mcp_server.billing.invoice_repository import InvoiceRepository
from apps.mcp_server.billing.invoice_service import InvoiceService
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.system.agent_trace_repository import AgentTraceRepository
from apps.mcp_server.system.agent_trace_service import AgentTraceService
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import AuthService
from apps.mcp_server.system.dashboard_repository import DashboardRepository


def _setup_client(tmp_path, monkeypatch):
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "OwnerPass123!")
    db_path = tmp_path / "inventory.sqlite3"
    products = ProductRepository(db_path)
    p1 = products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=50.0,
            unit="pack",
            stock_quantity=2,
            low_stock_threshold=5,
        )
    )
    p2 = products.create(
        ProductCreateInput(
            name="Sugar",
            sku="SUG-001",
            unit_price=40.0,
            unit="kg",
            stock_quantity=10,
            low_stock_threshold=2,
        )
    )
    orders = OrderRepository(products)
    payments = PaymentSimulationService(PaymentRepository(orders))
    invoices = InvoiceService(InvoiceRepository(orders))
    dashboard_repo = DashboardRepository(products)
    auth_service = AuthService(AuthRepository(products))
    trace_service = AgentTraceService(AgentTraceRepository(products))
    app = create_payment_api(
        payments,
        invoice_service=invoices,
        dashboard_repository=dashboard_repo,
        auth_service=auth_service,
        trace_service=trace_service,
    )
    client = TestClient(app)
    login = client.post(
        "/auth/login",
        json={"username": "owner", "password": "OwnerPass123!"},
    )
    assert login.status_code == 200
    return client, login.json()["csrf_token"], p1, p2, db_path


def test_f12_supplier_reorder_approval_lifecycle_and_guards(tmp_path, monkeypatch) -> None:
    client, csrf, tea, _sugar, _db = _setup_client(tmp_path, monkeypatch)

    # Unauthenticated blocked
    assert TestClient(client.app).get("/dashboard/approvals").status_code == 401

    approvals = client.get("/dashboard/approvals")
    assert approvals.status_code == 200
    recs = approvals.json()["recommendations"]
    assert len(recs) == 1
    assert recs[0]["product_id"] == tea.product_id
    assert recs[0]["recommended_qty"] == 8  # (5*2) - 2

    # CSRF required
    bad_csrf = client.post(
        "/dashboard/approvals",
        json={
            "product_id": tea.product_id,
            "supplier_name": "Assam Distributors",
            "recommended_qty": 8,
            "estimated_unit_cost_paise": 4500,
            "idempotency_key": str(uuid4()),
        },
    )
    assert bad_csrf.status_code == 403

    key = str(uuid4())
    created = client.post(
        "/dashboard/approvals",
        headers={"X-CSRF-Token": csrf},
        json={
            "product_id": tea.product_id,
            "supplier_name": "Assam Distributors",
            "recommended_qty": 8,
            "estimated_unit_cost_paise": 4500,
            "idempotency_key": key,
        },
    )
    assert created.status_code == 201
    reorder_id = created.json()["reorder_id"]
    assert created.json()["estimated_total_paise"] == 36000
    assert created.json()["status"] == "pending_approval"

    # Duplicate active pending approval blocked
    dup = client.post(
        "/dashboard/approvals",
        headers={"X-CSRF-Token": csrf},
        json={
            "product_id": tea.product_id,
            "supplier_name": "Assam Distributors",
            "recommended_qty": 8,
            "estimated_unit_cost_paise": 4500,
            "idempotency_key": str(uuid4()),
        },
    )
    assert dup.status_code == 409

    # Approve once succeeds
    approved = client.post(
        f"/dashboard/approvals/{reorder_id}/decide",
        headers={"X-CSRF-Token": csrf},
        json={"decision": "approved", "decision_note": "Approved for Monday delivery"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    # Second decision blocked
    second_decide = client.post(
        f"/dashboard/approvals/{reorder_id}/decide",
        headers={"X-CSRF-Token": csrf},
        json={"decision": "rejected"},
    )
    assert second_decide.status_code == 409


def test_f13_udhaar_credit_limit_partial_repayment_and_overdue(tmp_path, monkeypatch) -> None:
    client, csrf, _tea, _sugar, _db = _setup_client(tmp_path, monkeypatch)

    cust = client.post(
        "/dashboard/customers",
        headers={"X-CSRF-Token": csrf},
        json={"name": "Ramesh Sharma", "phone": "9999900000", "credit_limit_paise": 50000},
    )
    assert cust.status_code == 201
    cust_id = cust.json()["customer_id"]

    # Exceeding credit limit fails
    over_limit = client.post(
        "/dashboard/ledger/credit",
        headers={"X-CSRF-Token": csrf},
        json={
            "customer_id": cust_id,
            "amount_paise": 60000,
            "idempotency_key": str(uuid4()),
        },
    )
    assert over_limit.status_code == 409

    # Valid debit with past due date -> overdue
    past_due = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
    debit = client.post(
        "/dashboard/ledger/credit",
        headers={"X-CSRF-Token": csrf},
        json={
            "customer_id": cust_id,
            "amount_paise": 30000,
            "due_date": past_due,
            "idempotency_key": str(uuid4()),
            "notes": "Monthly ration",
        },
    )
    assert debit.status_code == 201
    assert debit.json()["balance_after_paise"] == 30000

    customers_list = client.get("/dashboard/customers?overdue_only=true")
    assert customers_list.status_code == 200
    assert customers_list.json()["total"] == 1
    assert customers_list.json()["customers"][0]["is_overdue"] is True

    # Over-repayment blocked
    over_repay = client.post(
        "/dashboard/ledger/repayment",
        headers={"X-CSRF-Token": csrf},
        json={
            "customer_id": cust_id,
            "amount_paise": 35000,
            "repayment_method": "upi",
            "idempotency_key": str(uuid4()),
        },
    )
    assert over_repay.status_code == 409

    # Partial repayment succeeds
    partial = client.post(
        "/dashboard/ledger/repayment",
        headers={"X-CSRF-Token": csrf},
        json={
            "customer_id": cust_id,
            "amount_paise": 12000,
            "repayment_method": "cash",
            "idempotency_key": str(uuid4()),
        },
    )
    assert partial.status_code == 201
    assert partial.json()["balance_after_paise"] == 18000

    ledger = client.get(f"/dashboard/ledger?customer_id={cust_id}")
    assert ledger.status_code == 200
    assert ledger.json()["total"] == 2


def test_f14_business_summary_deterministic_and_ollama_fallback(tmp_path, monkeypatch) -> None:
    client, csrf, _tea, _sugar, _db = _setup_client(tmp_path, monkeypatch)

    # Tea: 2 * 5000 = 10000 paise; Sugar: 10 * 4000 = 40000 paise -> total valuation 50000 paise
    summary_resp = client.get("/dashboard/business-summary")
    assert summary_resp.status_code == 200
    data = summary_resp.json()
    assert data["inventory"]["total_products"] == 2
    assert data["inventory"]["low_stock_count"] == 1
    assert data["inventory"]["inventory_valuation_paise"] == 50000

    # Point Ollama to unused loopback port to test graceful fallback
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:19999")
    explain_resp = client.post(
        "/dashboard/business-summary/explain",
        headers={"X-CSRF-Token": csrf},
    )
    assert explain_resp.status_code == 200
    assert explain_resp.json()["explanation"]["available"] is False
    assert explain_resp.json()["summary"]["inventory"]["inventory_valuation_paise"] == 50000
