import pytest
import httpx
from mcp import types

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import (
    ConfirmOrderInput,
    CreateOrderDraftInput,
    OrderInput,
    OrderParseOutput,
    ParsedOrderItem,
)
from apps.mcp_server.orders.order_service import OrderService
from apps.mcp_server.main import LocalMcpApplication, configure_local_transport_security
from nitrostack import NitroTestingModule

CREATE_KEY = "20000000-0000-4000-8000-000000000001"
CONFIRM_KEY = "20000000-0000-4000-8000-000000000002"
PAYMENT_KEY = "20000000-0000-4000-8000-000000000003"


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
async def test_billing_tools_use_shared_service_and_preserve_f06_reservations(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    products = ProductRepository(tmp_path / "inventory.sqlite3")
    tea = products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=1.23,
            unit="pack",
            stock_quantity=3,
        )
    )
    orders = OrderRepository(products)
    payment_repository = PaymentRepository(orders)
    payment_service = PaymentSimulationService(payment_repository)

    async with await NitroTestingModule.create(
        AppModule,
        overrides={
            ProductRepository: products,
            OrderRepository: orders,
            PaymentRepository: payment_repository,
            PaymentSimulationService: payment_service,
            OllamaOrderParser: StubOrderParser(),
        },
    ) as harness:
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
        assert created["amount_paise"] == 246
        assert created["status"] == "PENDING"
        assert created["simulation_action_token"]

        paid = await harness.call_tool(
            "mark_payment_paid",
            {
                "payment_id": created["id"],
                "simulation_action_token": created["simulation_action_token"],
            },
        )
        assert paid["status"] == "PAID_SIMULATED"
        assert paid["simulation_action_token"] is None
        assert products.get(tea.product_id).stock_quantity == 3
        assert orders.reservations_for_order(order_id) == [(tea.product_id, 2)]

        handler = harness.app.mcp_server.request_handlers[types.ListToolsRequest]
        response = await handler(types.ListToolsRequest(method="tools/list"))
        tools = {item.name: item for item in response.root.tools}

    assert {
        "create_simulated_upi_payment",
        "mark_payment_paid",
        "mark_payment_failed",
    }.issubset(tools)
    assert tools["create_simulated_upi_payment"].annotations.idempotent_hint is True
    assert tools["mark_payment_paid"].annotations.idempotent_hint is False
    assert "simulate_order_payment_success" not in tools


@pytest.mark.asyncio
async def test_payment_rest_routes_are_mounted_inside_local_transport_security(
    tmp_path, monkeypatch
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(database_path))
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    products = ProductRepository()
    product = products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=1.23,
            unit="pack",
            stock_quantity=3,
        )
    )
    orders = OrderRepository(products)
    order_service = OrderService(StubOrderParser(), orders)
    draft = order_service.create_order_draft(
        CreateOrderDraftInput(
            order_text="2 packs tea",
            idempotency_key="30000000-0000-4000-8000-000000000001",
        )
    )
    assert draft.order is not None
    order_id = draft.order.order_id
    order_service.confirm_order(
        ConfirmOrderInput(
            order_id=order_id,
            confirmation="CONFIRM",
            idempotency_key="30000000-0000-4000-8000-000000000002",
        )
    )

    application = LocalMcpApplication(AppModule).get_combined_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="http://127.0.0.1:3000",
    ) as client:
        created = await client.post(
            "/api/payments/simulated",
            json={
                "order_id": order_id,
                "idempotency_key": "30000000-0000-4000-8000-000000000003",
            },
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert created.status_code == 201
        data = created.json()

        completed = await client.post(
            f"/api/payments/simulated/{data['id']}/complete",
            json={
                "order_id": order_id,
                "action": "success",
                "simulation_action_token": data["simulation_action_token"],
            },
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "PAID_SIMULATED"

        rejected_origin = await client.get(
            f"/api/payments/simulated/{data['id']}",
            headers={
                "Host": "127.0.0.1:3000",
                "Origin": "https://attacker.example",
            },
        )
        assert rejected_origin.status_code == 403

        rejected_host = await client.get(
            f"/api/payments/simulated/{data['id']}",
            headers={"Host": "attacker.example"},
        )
        assert rejected_host.status_code == 421

    assert products.get(product.product_id).stock_quantity == 3
    assert orders.reservations_for_order(order_id) == [(product.product_id, 2)]
