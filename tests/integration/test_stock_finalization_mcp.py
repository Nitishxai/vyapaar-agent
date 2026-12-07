import sqlite3

import pytest
from mcp import types
from nitrostack import NitroTestingModule

from apps.mcp_server.app_module import AppModule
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
from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import (
    OrderInput,
    OrderParseOutput,
    ParsedOrderItem,
)

CREATE_KEY = "40000000-0000-4000-8000-000000000001"
CONFIRM_KEY = "40000000-0000-4000-8000-000000000002"
PAYMENT_KEY = "40000000-0000-4000-8000-000000000003"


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
            message="Verified order details.",
        )


@pytest.mark.asyncio
async def test_confirm_stock_deduction_mcp_tool_end_to_end(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    db_path = tmp_path / "inventory.sqlite3"
    products = ProductRepository(db_path)
    tea = products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=12.5, unit="pack",
            stock_quantity=5,
        )
    )
    orders = OrderRepository(products)
    payment_repository = PaymentRepository(orders)
    payment_service = PaymentSimulationService(payment_repository)
    finalization_repo = StockFinalizationRepository(products)
    finalization_service = StockFinalizationService(finalization_repo)

    async with await NitroTestingModule.create(
        AppModule,
        overrides={
            ProductRepository: products,
            OrderRepository: orders,
            PaymentRepository: payment_repository,
            PaymentSimulationService: payment_service,
            StockFinalizationRepository: finalization_repo,
            StockFinalizationService: finalization_service,
            OllamaOrderParser: StubOrderParser(),
        },
    ) as harness:
        handler = harness.app.mcp_server.request_handlers[types.ListToolsRequest]
        response = await handler(types.ListToolsRequest(method="tools/list"))
        tools = {item.name: item for item in response.root.tools}
        assert "confirm_stock_deduction" in tools
        assert tools["confirm_stock_deduction"].annotations.idempotent_hint is False
        assert tools["confirm_stock_deduction"].annotations.read_only_hint is False

        draft = await harness.call_tool(
            "create_order_draft",
            {"order_text": "2 packs tea", "idempotency_key": CREATE_KEY},
        )
        order_id = draft["order"]["order_id"]

        await harness.call_tool(
            "confirm_order",
            {
                "order_id": order_id,
                "confirmation": "CONFIRM",
                "idempotency_key": CONFIRM_KEY,
            },
        )
        created = await harness.call_tool(
            "create_simulated_upi_payment",
            {"order_id": order_id, "idempotency_key": PAYMENT_KEY},
        )
        paid = await harness.call_tool(
            "mark_payment_paid",
            {
                "payment_id": created["id"],
                "simulation_action_token": created["simulation_action_token"],
            },
        )
        assert paid["status"] == "PAID_SIMULATED"

        finalized = await harness.call_tool(
            "confirm_stock_deduction",
            {"order_id": order_id, "payment_id": created["id"]},
        )
        assert finalized["order_id"] == order_id
        assert finalized["payment_id"] == created["id"]
        assert finalized["order_status"] == "paid"
        assert finalized["payment_status"] == "PAID_SIMULATED"
        assert len(finalized["movements"]) == 1
        assert finalized["movements"][0]["product_id"] == tea.product_id
        assert finalized["movements"][0]["quantity_deducted"] == 2
        assert finalized["movements"][0]["remaining_stock"] == 3
        assert finalized["finalized_at"]

        updated_product = await harness.call_tool(
            "get_product", {"product_id": tea.product_id}
        )
        assert updated_product["stock_quantity"] == 3

        updated_order = await harness.call_tool("get_order", {"order_id": order_id})
        assert updated_order["status"] == "paid"

        duplicate = await harness.call_tool(
            "confirm_stock_deduction",
            {"order_id": order_id, "payment_id": created["id"]},
        )
        assert "already been finalized" in str(duplicate)

    with sqlite3.connect(db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE order_id = ?", (order_id,)
            ).fetchone()[0]
            == 1
        )
