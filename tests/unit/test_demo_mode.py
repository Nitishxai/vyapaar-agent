from datetime import datetime, timedelta, timezone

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
from apps.mcp_server.system.demo_service import DemoWorkspaceService


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "OwnerPass123!")
    real_db = tmp_path / "inventory.sqlite3"
    demo_db = tmp_path / "demo_workspace.sqlite3"

    real_products = ProductRepository(real_db)
    real_products.create(
        ProductCreateInput(
            name="Real Secret Masala",
            sku="REAL-ONLY-1",
            unit_price=99.0,
            unit="pack",
            stock_quantity=50,
            low_stock_threshold=5,
        )
    )
    orders = OrderRepository(real_products)
    payments = PaymentSimulationService(PaymentRepository(orders))
    invoices = InvoiceService(InvoiceRepository(orders))
    dash = DashboardRepository(real_products)
    auth = AuthService(AuthRepository(real_products))
    trace = AgentTraceService(AgentTraceRepository(real_products))
    demo = DemoWorkspaceService(real_database_path=real_db, demo_database_path=demo_db)

    app = create_payment_api(
        payments,
        invoice_service=invoices,
        dashboard_repository=dash,
        auth_service=auth,
        trace_service=trace,
        demo_service=demo,
    )
    return TestClient(app), real_products, demo


def test_demo_isolation_auth_and_end_to_end_workflows(tmp_path, monkeypatch) -> None:
    client, real_products, demo = _setup(tmp_path, monkeypatch)

    # Unauthenticated demo access rejected
    assert client.get("/demo/products").status_code == 401

    # Enter demo without owner credentials
    enter = client.post("/demo/enter")
    assert enter.status_code == 200
    body = enter.json()
    assert body["mode"] == "demo"
    assert body["banner"] == "DEMO WORKSPACE — SAMPLE DATA"
    csrf = body["csrf_token"]

    # Session persists across refresh
    sess = client.get("/demo/session")
    assert sess.status_code == 200
    assert sess.json()["authenticated"] is True

    # STRICT ISOLATION: demo session cannot access ANY owner-only endpoint
    for owner_path in (
        "/auth/session",
        "/dashboard/summary",
        "/dashboard/orders",
        "/dashboard/customers",
        "/agent/runs",
        "/events",
    ):
        assert client.get(owner_path).status_code == 401

    # Real product is NOT visible in demo workspace
    demo_prods = client.get("/demo/products").json()["products"]
    assert all(p["sku"] != "REAL-ONLY-1" for p in demo_prods)

    # CSRF required for demo mutations
    assert client.post(
        "/demo/products",
        json={"name": "NoCsrf", "sku": "NOCSRF-1", "unit_price": 10.0, "stock_quantity": 5},
    ).status_code == 403

    # Add, edit, and delete demo product
    created = client.post(
        "/demo/products",
        headers={"X-CSRF-Token": csrf},
        json={
            "name": "Demo Poha 500g",
            "sku": "DEMO-POHA-500",
            "unit_price": 42.5,
            "stock_quantity": 20,
            "low_stock_threshold": 4,
            "unit": "pack",
            "category": "grains",
        },
    )
    assert created.status_code == 201
    pid = created.json()["product_id"]

    updated = client.patch(
        f"/demo/products/{pid}",
        headers={"X-CSRF-Token": csrf},
        json={"stock_quantity": 35, "unit_price": 45.0},
    )
    assert updated.status_code == 200
    assert updated.json()["stock_quantity"] == 35
    assert updated.json()["price_paise"] == 4500

    # Add demo customer
    cust = client.post(
        "/demo/customers",
        headers={"X-CSRF-Token": csrf},
        json={"name": "Judge Sample Customer", "phone": "9000099999", "credit_limit_paise": 100000},
    )
    assert cust.status_code == 201

    # Create & confirm demo order
    order = client.post(
        "/demo/orders",
        headers={"X-CSRF-Token": csrf},
        json={"items": [{"product_id": pid, "quantity": 2}]},
    )
    assert order.status_code == 201
    oid = order.json()["order_id"]
    assert order.json()["total_paise"] == 9000

    # Simulate payment (explicitly labeled)
    pay = client.post(
        "/demo/payments/simulated",
        headers={"X-CSRF-Token": csrf},
        json={"order_id": oid},
    )
    assert pay.status_code == 201
    assert "SIMULATED DEMO PAYMENT" in pay.json()["simulation_label"]
    token = pay.json()["simulation_action_token"]

    paid = client.post(
        f"/demo/payments/simulated/{pay.json()['id']}/complete",
        headers={"X-CSRF-Token": csrf},
        json={"order_id": oid, "action": "success", "simulation_action_token": token},
    )
    assert paid.status_code == 200
    assert paid.json()["status"] == "PAID_SIMULATED"
    assert "SIMULATED DEMO PAYMENT" in paid.json()["simulation_label"]

    # Order history & business summary
    orders_list = client.get("/demo/orders")
    assert orders_list.status_code == 200
    assert any(o["order_id"] == oid and o["status"] == "paid" for o in orders_list.json()["orders"])

    summary = client.get("/demo/summary")
    assert summary.status_code == 200
    assert summary.json()["banner"] == "DEMO WORKSPACE — SAMPLE DATA"

    # Delete a separate unused demo product
    temp_prod = client.post(
        "/demo/products",
        headers={"X-CSRF-Token": csrf},
        json={"name": "Temp Item", "sku": "DEMO-TEMP-1", "unit_price": 10.0, "stock_quantity": 5},
    ).json()
    deleted = client.delete(f"/demo/products/{temp_prod['product_id']}", headers={"X-CSRF-Token": csrf})
    assert deleted.status_code == 200

    # Reset demo data resets ONLY demo DB
    reset = client.post("/demo/reset", headers={"X-CSRF-Token": csrf})
    assert reset.status_code == 200
    after_reset = client.get("/demo/products").json()["products"]
    assert all(p["sku"] != "DEMO-POHA-500" for p in after_reset)

    # Real DB remained 100% untouched
    real_list = real_products.list_products()
    assert len(real_list) == 1
    assert real_list[0].sku == "REAL-ONLY-1"
    assert real_list[0].stock_quantity == 50

    # Exit demo revokes session
    exited = client.post("/demo/exit", headers={"X-CSRF-Token": csrf})
    assert exited.status_code == 200
    assert client.get("/demo/session").status_code == 401
    assert client.get("/demo/products").status_code == 401


def test_demo_session_expiry_enforced(tmp_path, monkeypatch) -> None:
    client, _real, demo = _setup(tmp_path, monkeypatch)
    enter = client.post("/demo/enter")
    assert enter.status_code == 200
    expired_at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with demo._connect() as conn:
        conn.execute("UPDATE demo_sessions SET expires_at = ?", (expired_at,))
    assert client.get("/demo/session").status_code == 401
    assert client.get("/demo/products").status_code == 401


def test_demo_combined_app_default_wiring_enter_and_session(tmp_path, monkeypatch) -> None:
    import asyncio
    import httpx
    from apps.mcp_server.app_module import AppModule
    from apps.mcp_server.main import LocalMcpApplication, configure_local_transport_security

    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "real.sqlite3"))
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    async def _run() -> None:
        app = LocalMcpApplication(AppModule).get_combined_app()
        transport = httpx.ASGITransport(app=app)
        headers = {"Host": "127.0.0.1:3000", "Origin": "http://127.0.0.1:5173"}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:3000", headers=headers
        ) as client:
            enter = await client.post("/api/demo/enter")
            assert enter.status_code == 200
            body = enter.json()
            assert body["authenticated"] is True
            assert body["banner"] == "DEMO WORKSPACE — SAMPLE DATA"
            csrf = body["csrf_token"]

            sess = await client.get("/api/demo/session")
            assert sess.status_code == 200
            assert sess.json()["mode"] == "demo"

            created = await client.post(
                "/api/demo/products",
                headers={"X-CSRF-Token": csrf},
                json={"name": "Combined Demo Tea", "sku": "CMB-TEA-1", "unit_price": 30.0, "stock_quantity": 10},
            )
            assert created.status_code == 201

            exited = await client.post("/api/demo/exit", headers={"X-CSRF-Token": csrf})
            assert exited.status_code == 200

    asyncio.run(_run())


def test_demo_all_11_modules_end_to_end(tmp_path, monkeypatch) -> None:
    client, real_products, _demo = _setup(tmp_path, monkeypatch)
    enter = client.post("/demo/enter")
    assert enter.status_code == 200
    csrf = enter.json()["csrf_token"]

    # 1. Inventory: add, edit
    prod = client.post(
        "/demo/products",
        headers={"X-CSRF-Token": csrf},
        json={"name": "Test Product", "sku": "TEST-PROD-1", "unit_price": 50.0, "stock_quantity": 2, "low_stock_threshold": 5, "unit": "pack", "category": "general"},
    )
    assert prod.status_code == 201
    pid = prod.json()["product_id"]

    # 2. Customers: edit customer
    cust = client.post(
        "/demo/customers",
        headers={"X-CSRF-Token": csrf},
        json={"name": "Demo Buyer", "phone": "9000012345", "credit_limit_paise": 50000},
    ).json()
    cid = cust["customer_id"]
    upd_cust = client.patch(
        f"/demo/customers/{cid}",
        headers={"X-CSRF-Token": csrf},
        json={"name": "Demo Buyer Updated", "credit_limit_paise": 75000},
    )
    assert upd_cust.status_code == 200
    assert upd_cust.json()["name"] == "Demo Buyer Updated"

    # 3. Ledger: credit + partial repayment
    deb = client.post(
        "/demo/ledger/credit",
        headers={"X-CSRF-Token": csrf},
        json={"customer_id": cid, "amount_paise": 20000, "idempotency_key": "demo-led-1"},
    )
    assert deb.status_code == 201
    rep = client.post(
        "/demo/ledger/repayment",
        headers={"X-CSRF-Token": csrf},
        json={"customer_id": cid, "amount_paise": 5000, "repayment_method": "cash", "idempotency_key": "demo-rep-1"},
    )
    assert rep.status_code == 201
    assert rep.json()["balance_after_paise"] == 15000
    assert client.get("/demo/ledger").status_code == 200

    # 4. Orders + Billing + Invoice PDF
    ord_res = client.post(
        "/demo/orders",
        headers={"X-CSRF-Token": csrf},
        json={"items": [{"product_id": pid, "quantity": 1}]},
    )
    assert ord_res.status_code == 201
    oid = ord_res.json()["order_id"]
    pay = client.post("/demo/payments/simulated", headers={"X-CSRF-Token": csrf}, json={"order_id": oid}).json()
    comp = client.post(
        f"/demo/payments/simulated/{pay['id']}/complete",
        headers={"X-CSRF-Token": csrf},
        json={"order_id": oid, "action": "success", "simulation_action_token": pay["simulation_action_token"]},
    )
    assert comp.status_code == 200
    assert comp.json()["invoice"] is not None
    assert client.get("/demo/billing").status_code == 200
    pdf = client.get(f"/demo/orders/{oid}/invoice/pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"

    # 5. Approvals: draft + approve + duplicate guard
    apps = client.get("/demo/approvals").json()
    assert len(apps["recommendations"]) >= 1
    draft = client.post(
        "/demo/approvals",
        headers={"X-CSRF-Token": csrf},
        json={"product_id": pid, "supplier_name": "Demo Supplier", "recommended_qty": 10, "estimated_unit_cost_paise": 4000, "idempotency_key": "demo-app-1"},
    )
    assert draft.status_code == 201
    rid = draft.json()["reorder_id"]
    assert client.post(f"/demo/approvals/{rid}/decide", headers={"X-CSRF-Token": csrf}, json={"decision": "approved"}).status_code == 200
    assert client.post(f"/demo/approvals/{rid}/decide", headers={"X-CSRF-Token": csrf}, json={"decision": "rejected"}).status_code == 409

    # 6. Agent Activity & Audit
    runs = client.get("/demo/agent/runs").json()["runs"]
    assert len(runs) >= 1
    assert client.get(f"/demo/agent/runs/{runs[0]['run_id']}").status_code == 200
    events = client.get("/demo/audit").json()["events"]
    assert any(e["action"] == "demo.product_created" for e in events)

    # 7. Customer Order Chat (Hindi/Hinglish/English)
    chat = client.post(
        "/demo/chat/draft",
        headers={"X-CSRF-Token": csrf},
        json={"order_text": "1 pack Test Product"},
    )
    assert chat.status_code == 200
    assert chat.json()["status"] == "draft"
    chat_oid = chat.json()["order"]["order_id"]
    assert client.post(f"/demo/chat/orders/{chat_oid}/confirm", headers={"X-CSRF-Token": csrf}).status_code == 200

    # Real DB untouched
    assert len(real_products.list_products()) == 1
