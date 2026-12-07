from uuid import UUID

import httpx
import pytest

from apps.api.payment_api import create_payment_api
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
from apps.mcp_server.system.auth_service import AuthService
from apps.mcp_server.system.dashboard_repository import DashboardRepository

CREATE_KEY_1 = UUID("70000000-0000-4000-8000-000000000001")
CONFIRM_KEY_1 = UUID("70000000-0000-4000-8000-000000000002")
PAYMENT_KEY_1 = UUID("70000000-0000-4000-8000-000000000003")
CREATE_KEY_2 = UUID("70000000-0000-4000-8000-000000000011")


class FixedParser:
    def parse(self, _input: OrderInput) -> OrderParseOutput:
        return OrderParseOutput(
            status="parsed",
            items=[
                ParsedOrderItem(
                    product_name="Tea",
                    quantity=2,
                    product_evidence="Tea",
                    quantity_evidence="2",
                    unit="pack",
                    unit_evidence="packs",
                )
            ],
            message="Order parsed.",
        )


@pytest.mark.asyncio
async def test_dashboard_endpoints_return_real_db_data_and_hide_secrets(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    db_path = tmp_path / "inventory.sqlite3"
    products = ProductRepository(db_path)
    products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=25.0, unit="pack",
            stock_quantity=4,
            low_stock_threshold=2,
        )
    )
    products.create(
        ProductCreateInput(
            name="Sugar",
            sku="SUG-001",
            unit_price=40.0,
            stock_quantity=1,
            low_stock_threshold=2,
        )
    )

    orders = OrderRepository(products)
    order_service = OrderService(FixedParser(), orders)

    # Order 1: finalized + invoiced
    draft_1 = order_service.create_order_draft(
        CreateOrderDraftInput(order_text="2 packs tea", idempotency_key=CREATE_KEY_1)
    )
    assert draft_1.order is not None
    order_1 = draft_1.order.order_id
    order_service.confirm_order(
        ConfirmOrderInput(
            order_id=order_1, confirmation="CONFIRM", idempotency_key=CONFIRM_KEY_1
        )
    )
    payments = PaymentSimulationService(PaymentRepository(orders))
    session = payments.create_session(order_id=order_1, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    paid = payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )
    finalization = StockFinalizationService(StockFinalizationRepository(products))
    finalization.confirm_stock_deduction(order_id=order_1, payment_id=paid.id)
    invoices = InvoiceService(InvoiceRepository(orders))
    meta = invoices.issue_or_get_invoice(
        order_id=order_1,
        payment_id=paid.id,
        simulated_reference=paid.simulated_reference,
        payment_idempotency_key=PAYMENT_KEY_1,
    )

    # Order 2: draft (pending approval)
    draft_2 = order_service.create_order_draft(
        CreateOrderDraftInput(order_text="2 packs tea", idempotency_key=CREATE_KEY_2)
    )
    assert draft_2.order is not None

    auth_service = AuthService(AuthRepository(products))
    auth_service.bootstrap_owner(username="owner", password="StrongPassword!123")
    dashboard_repo = DashboardRepository(products)
    api = create_payment_api(
        payments,
        invoice_service=invoices,
        dashboard_repository=dashboard_repo,
        auth_service=auth_service,
    )
    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        unauth_res = await client.get("/dashboard/summary")
        assert unauth_res.status_code == 401
        login_res = await client.post(
            "/auth/login",
            json={"username": "owner", "password": "StrongPassword!123"},
        )
        assert login_res.status_code == 200
        summary_res = await client.get("/dashboard/summary")
        assert summary_res.status_code == 200
        summary = summary_res.json()
        assert summary["total_orders"] == 2
        assert summary["completed_orders"] == 1
        assert summary["pending_orders"] == 1
        assert summary["draft_orders"] == 1
        assert summary["total_products"] == 2
        assert summary["low_stock_count"] == 2
        assert summary["paid_simulated_count"] == 1
        assert summary["paid_simulated_total_paise"] == 5000
        assert summary["invoices_count"] == 1
        assert summary["pending_approvals_count"] == 1
        assert summary["capabilities"]["ledger_implemented"] is False
        assert summary["capabilities"]["customers_table_available"] is False

        orders_res = await client.get("/dashboard/orders?status=paid")
        assert orders_res.status_code == 200
        orders_body = orders_res.json()
        assert orders_body["total"] == 1
        assert orders_body["orders"][0]["order_id"] == order_1
        assert orders_body["orders"][0]["items"][0]["product_name"] == "Tea"

        billing_res = await client.get("/dashboard/billing")
        assert billing_res.status_code == 200
        billing_body = billing_res.json()
        assert billing_body["total"] == 1
        payment_row = billing_body["payments"][0]
        assert payment_row["status"] == "PAID_SIMULATED"
        assert payment_row["invoice_number"] == meta.invoice_number
        assert "idempotency_key" not in payment_row
        assert "simulation_action_token" not in payment_row

        audit_res = await client.get("/dashboard/audit")
        assert audit_res.status_code == 200
        audit_body = audit_res.json()
        assert audit_body["total"] >= 3
        for event in audit_body["events"]:
            assert "token" not in str(event["summary"]).lower()

        invalid_filter = await client.get("/dashboard/orders?status=bogus")
        assert invalid_filter.status_code == 422

        invalid_limit = await client.get("/dashboard/orders?limit=500")
        assert invalid_limit.status_code == 422

        invalid_offset = await client.get("/dashboard/orders?offset=100001")
        assert invalid_offset.status_code == 422

        paginated = await client.get("/dashboard/orders?limit=1&offset=1")
        assert paginated.status_code == 200
        assert paginated.json()["total"] == 2
        assert len(paginated.json()["orders"]) == 1
