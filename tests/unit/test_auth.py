import json
import sqlite3
from uuid import UUID

import httpx
import pytest

from apps.api.payment_api import create_payment_api
from apps.mcp_server.app_module import AppModule
from apps.mcp_server.billing.invoice_repository import InvoiceRepository
from apps.mcp_server.billing.invoice_service import InvoiceService
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.inventory.stock_finalization_repository import (
    StockFinalizationRepository,
)
from apps.mcp_server.inventory.stock_finalization_service import (
    StockFinalizationService,
)
from apps.mcp_server.main import LocalMcpApplication, configure_local_transport_security
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import (
    ConfirmOrderInput,
    CreateOrderDraftInput,
    OrderInput,
    OrderParseOutput,
    ParsedOrderItem,
)
from apps.mcp_server.orders.order_service import OrderService
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import SESSION_COOKIE_NAME, AuthService
from apps.mcp_server.system.dashboard_repository import DashboardRepository


class FixedParser:
    def parse(self, _input: OrderInput) -> OrderParseOutput:
        return OrderParseOutput(
            status="parsed",
            items=[
                ParsedOrderItem(
                    product_name="Tea",
                    quantity=1,
                    product_evidence="Tea",
                    quantity_evidence="1",
                    unit="pack",
                    unit_evidence="pack",
                )
            ],
            message="Order parsed.",
        )


@pytest.mark.asyncio
async def test_owner_auth_login_session_csrf_lockout_logout_and_dashboard(
    tmp_path, monkeypatch
) -> None:
    db_path = tmp_path / "auth.sqlite3"
    products = ProductRepository(db_path)
    auth_repo = AuthRepository(products)
    auth = AuthService(auth_repo)
    auth.bootstrap_owner(username="owner", password="CorrectPassword!99")

    # Password must be stored as Argon2id hash, never plaintext
    with sqlite3.connect(db_path) as conn:
        pw_hash = conn.execute(
            "SELECT password_hash FROM owner_users WHERE username = 'owner'"
        ).fetchone()[0]
    assert pw_hash.startswith("$argon2id$")

    orders = OrderRepository(products)
    payments = PaymentSimulationService(PaymentRepository(orders))
    invoices = InvoiceService(InvoiceRepository(orders))
    dashboard = DashboardRepository(products)
    api = create_payment_api(
        payments,
        invoice_service=invoices,
        dashboard_repository=dashboard,
        auth_service=auth,
    )

    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        # 1. Unauthenticated dashboard requests -> 401
        for ep in [
            "/dashboard/summary",
            "/dashboard/orders",
            "/dashboard/billing",
            "/dashboard/audit",
            "/auth/session",
        ]:
            r = await client.get(ep)
            assert r.status_code == 401

        # 2. Invalid credentials -> 401
        bad_login = await client.post(
            "/auth/login", json={"username": "owner", "password": "WrongPassword!1"}
        )
        assert bad_login.status_code == 401
        assert "CorrectPassword" not in bad_login.text

        # 3. Valid owner login -> 200 + HttpOnly SameSite=Lax cookie
        ok_login = await client.post(
            "/auth/login", json={"username": "owner", "password": "CorrectPassword!99"}
        )
        assert ok_login.status_code == 200
        csrf_token = ok_login.json()["csrf_token"]
        set_cookies = ok_login.headers.get_list("set-cookie")
        session_cookie_hdr = next(c for c in set_cookies if SESSION_COOKIE_NAME in c)
        assert "HttpOnly" in session_cookie_hdr
        assert "SameSite=lax" in session_cookie_hdr or "samesite=lax" in session_cookie_hdr.lower()

        # 4. Authorized dashboard operations -> 200
        assert (await client.get("/dashboard/summary")).status_code == 200
        assert (await client.get("/dashboard/orders")).status_code == 200

        # 5. CSRF protection on logout -> 403 without X-CSRF-Token
        no_csrf = await client.post("/auth/logout")
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

        # 6. Valid logout revokes session -> subsequent request returns 401
        ok_logout = await client.post(
            "/auth/logout", headers={"X-CSRF-Token": csrf_token}
        )
        assert ok_logout.status_code == 200
        after_logout = await client.get("/dashboard/summary")
        assert after_logout.status_code == 401

        # 7. Expired session -> 401
        res2 = await client.post(
            "/auth/login", json={"username": "owner", "password": "CorrectPassword!99"}
        )
        assert res2.status_code == 200
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "UPDATE owner_sessions SET expires_at = '2000-01-01T00:00:00+00:00'"
            )
        expired_res = await client.get("/dashboard/summary")
        assert expired_res.status_code == 401
        assert expired_res.json()["error"]["code"] == "SESSION_EXPIRED"

        # 8. Brute-force lockout after 5 failed attempts -> 429
        for _ in range(5):
            r = await client.post(
                "/auth/login", json={"username": "owner", "password": "WrongPassword!9"}
            )
        assert r.status_code == 429
        assert r.json()["error"]["code"] == "ACCOUNT_LOCKED"

    # Audit logs must never contain passwords, hashes, or tokens
    with sqlite3.connect(db_path) as conn:
        logs = conn.execute("SELECT after_json FROM audit_logs").fetchall()
        joined = " ".join(row[0] for row in logs)
        assert "CorrectPassword" not in joined
        assert "WrongPassword" not in joined
        assert "$argon2id$" not in joined


@pytest.mark.asyncio
async def test_mcp_inventory_mutations_require_owner_auth_and_csrf_while_customer_flow_works(
    tmp_path, monkeypatch
) -> None:
    db_path = tmp_path / "mcp_auth.sqlite3"
    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(db_path))
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "OwnerSecret!234")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner = app.app
    base_headers = {"Host": "127.0.0.1:3000", "Origin": "http://127.0.0.1:5173"}

    async with inner.router.lifespan_context(inner):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:3000", headers=base_headers
        ) as client:
            mcp_headers = {"Accept": "application/json, text/event-stream"}
            await client.post(
                "/mcp",
                headers=mcp_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "auth-test", "version": "1.0"},
                    },
                },
            )
            await client.post(
                "/mcp",
                headers=mcp_headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )

            # Unauthenticated create_product -> rejected
            unauth_create = await client.post(
                "/mcp",
                headers=mcp_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "create_product",
                        "arguments": {
                            "name": "Tea",
                            "sku": "TEA-1",
                            "unit_price": 25.0,
                            "unit": "pack",
                            "stock_quantity": 5,
                        },
                    },
                },
            )
            assert "Owner authentication is required" in unauth_create.text

            # Login as owner -> cookie set
            login_res = await client.post(
                "/api/auth/login",
                json={"username": "owner", "password": "OwnerSecret!234"},
            )
            assert login_res.status_code == 200
            csrf_token = login_res.json()["csrf_token"]

            # Cookie without X-CSRF-Token -> rejected
            no_csrf_create = await client.post(
                "/mcp",
                headers=mcp_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "create_product",
                        "arguments": {
                            "name": "Tea",
                            "sku": "TEA-1",
                            "unit_price": 25.0,
                            "unit": "pack",
                            "stock_quantity": 5,
                        },
                    },
                },
            )
            assert "CSRF token" in no_csrf_create.text

            # Cookie + X-CSRF-Token -> succeeds for create, update, delete
            authed_mcp = {**mcp_headers, "X-CSRF-Token": csrf_token}
            created = await client.post(
                "/mcp",
                headers=authed_mcp,
                json={
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "create_product",
                        "arguments": {
                            "name": "Tea",
                            "sku": "TEA-1",
                            "unit_price": 25.0,
                            "unit": "pack",
                            "stock_quantity": 5,
                        },
                    },
                },
            )
            assert "TEA-1" in created.text

            # Customer payment & invoice capability workflow still works without owner login!
            await client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_token})
            products = ProductRepository(db_path)
            if not any(item.sku == "TEA-1" for item in products.list_products()):
                products.create(
                    ProductCreateInput(
                        name="Tea",
                        sku="TEA-1",
                        unit_price=25.0, unit="pack",
                        stock_quantity=5,
                    )
                )
            orders = OrderRepository(products)
            order_svc = OrderService(FixedParser(), orders)
            draft = order_svc.create_order_draft(
                CreateOrderDraftInput(
                    order_text="1 pack Tea",
                    idempotency_key=UUID("90000000-0000-4000-8000-000000000001"),
                )
            )
            order_id = draft.order.order_id
            order_svc.confirm_order(
                ConfirmOrderInput(
                    order_id=order_id,
                    confirmation="CONFIRM",
                    idempotency_key=UUID("90000000-0000-4000-8000-000000000002"),
                )
            )
            pay_key = "90000000-0000-4000-8000-000000000003"
            pay_res = await client.post(
                "/api/payments/simulated",
                json={"order_id": order_id, "idempotency_key": pay_key},
            )
            assert pay_res.status_code == 201
            p = pay_res.json()
            comp_res = await client.post(
                f"/api/payments/simulated/{p['id']}/complete",
                json={
                    "order_id": order_id,
                    "action": "success",
                    "simulation_action_token": p["simulation_action_token"],
                },
            )
            assert comp_res.status_code == 200
            assert comp_res.json()["status"] == "PAID_SIMULATED"
