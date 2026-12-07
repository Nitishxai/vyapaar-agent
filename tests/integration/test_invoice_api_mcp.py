import io
from uuid import UUID

import httpx
import pytest
from pypdf import PdfReader

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.inventory.stock_finalization_repository import (
    StockFinalizationRepository,
)
from apps.mcp_server.inventory.stock_finalization_service import (
    StockFinalizationService,
)
from apps.mcp_server.app_module import AppModule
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


class StubOrderParser:
    def parse(self, _order: OrderInput) -> OrderParseOutput:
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
async def test_invoice_routes_mounted_in_local_transport_security_end_to_end(
    tmp_path, monkeypatch
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(database_path))
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    products = ProductRepository()
    products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=12.5, unit="pack",
            stock_quantity=5,
        )
    )
    orders = OrderRepository(products)
    order_service = OrderService(StubOrderParser(), orders)
    draft = order_service.create_order_draft(
        CreateOrderDraftInput(
            order_text="2 packs tea",
            idempotency_key=UUID("60000000-0000-4000-8000-000000000001"),
        )
    )
    assert draft.order is not None
    order_id = draft.order.order_id
    order_service.confirm_order(
        ConfirmOrderInput(
            order_id=order_id,
            confirmation="CONFIRM",
            idempotency_key=UUID("60000000-0000-4000-8000-000000000002"),
        )
    )

    app = LocalMcpApplication(AppModule).get_combined_app()
    transport = httpx.ASGITransport(app=app)
    headers = {
        "Host": "127.0.0.1:3000",
        "Origin": "http://127.0.0.1:5173",
    }
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:3000", headers=headers
    ) as client:
        # F07 payment
        created = await client.post(
            "/api/payments/simulated",
            json={
                "order_id": order_id,
                "idempotency_key": "60000000-0000-4000-8000-000000000003",
            },
        )
        assert created.status_code == 201
        payment = created.json()

        paid = await client.post(
            f"/api/payments/simulated/{payment['id']}/complete",
            json={
                "order_id": order_id,
                "action": "success",
                "simulation_action_token": payment["simulation_action_token"],
            },
        )
        assert paid.status_code == 200
        assert paid.json()["status"] == "PAID_SIMULATED"

        # Before F08 finalization, invoice issuance must fail with 409
        pre_f08 = await client.post(
            f"/api/orders/{order_id}/invoice",
            json={
                "payment_id": payment["id"],
                "simulated_reference": payment["simulated_reference"],
                "payment_idempotency_key": "60000000-0000-4000-8000-000000000003",
            },
        )
        assert pre_f08.status_code == 409

        # F08 stock finalization
        finalization = StockFinalizationService(StockFinalizationRepository(products))
        finalized = finalization.confirm_stock_deduction(
            order_id=order_id, payment_id=payment["id"]
        )
        assert finalized.order_status == "paid"

        # F09 invoice issuance + download
        issued = await client.post(
            f"/api/orders/{order_id}/invoice",
            json={
                "payment_id": payment["id"],
                "simulated_reference": payment["simulated_reference"],
                "payment_idempotency_key": "60000000-0000-4000-8000-000000000003",
            },
        )
        assert issued.status_code == 200
        meta = issued.json()
        assert meta["total_paise"] == 2500

        dl = await client.get(
            f"/api/orders/{order_id}/invoice/download",
            headers={"Authorization": f"Bearer {meta['invoice_access_token']}"},
        )
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "application/pdf"
        reader = PdfReader(io.BytesIO(dl.content))
        text = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert meta["invoice_number"] in text
        assert "SIMULATED" in text
        assert "NO REAL MONEY TRANSFERRED" in text
