import sqlite3
from typing import NoReturn

import pytest
from mcp import types

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import OrderInput, OrderParseOutput, ParsedOrderItem
from nitrostack import NitroTestingModule

CREATE_KEY = "10000000-0000-4000-8000-000000000001"
CONFIRM_KEY = "10000000-0000-4000-8000-000000000002"
PAYMENT_KEY = "10000000-0000-4000-8000-000000000003"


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
async def test_order_service_tools_through_nitrostack_mcp(tmp_path) -> None:
    products = ProductRepository(tmp_path / "inventory.sqlite3")
    tea = products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=1.23,
            stock_quantity=3,
        )
    )
    orders = OrderRepository(products)

    async with await NitroTestingModule.create(
        AppModule,
        overrides={
            ProductRepository: products,
            OrderRepository: orders,
            OllamaOrderParser: StubOrderParser(),
        },
    ) as harness:
        draft = await harness.call_tool(
            "create_order_draft",
            {"order_text": "2 packs tea", "idempotency_key": CREATE_KEY},
        )
        assert draft["status"] == "draft"
        assert draft["order"]["total_paise"] == 246
        assert draft["order"]["items"][0]["unit_price_paise"] == 123
        assert products.get(tea.product_id).stock_quantity == 3

        confirmation = await harness.call_tool(
            "confirm_order",
            {
                "order_id": draft["order"]["order_id"],
                "confirmation": "CONFIRM",
                "idempotency_key": CONFIRM_KEY,
            },
        )
        assert confirmation["order"]["status"] == "confirmed"
        assert confirmation["replayed"] is False
        assert products.get(tea.product_id).stock_quantity == 3

        repeated_confirmation = await harness.call_tool(
            "confirm_order",
            {
                "order_id": draft["order"]["order_id"],
                "confirmation": "CONFIRM",
                "idempotency_key": CONFIRM_KEY,
            },
        )
        assert repeated_confirmation["replayed"] is True

        persisted = await harness.call_tool(
            "get_order", {"order_id": draft["order"]["order_id"]}
        )
        assert persisted["status"] == "confirmed"
        assert persisted["items"][0]["product_name"] == "Tea"

        paid = await harness.call_tool(
            "simulate_order_payment_success",
            {
                "order_id": draft["order"]["order_id"],
                "idempotency_key": PAYMENT_KEY,
            },
        )
        assert paid["order"]["status"] == "paid"
        assert products.get(tea.product_id).stock_quantity == 1

        handler = harness.app.mcp_server.request_handlers[types.ListToolsRequest]
        response = await handler(types.ListToolsRequest(method="tools/list"))
        tools = {item.name: item for item in response.root.tools}

    assert {
        "create_order_draft",
        "get_order",
        "confirm_order",
        "release_order_reservation",
        "simulate_order_payment_success",
        "parse_customer_order",
    }.issubset(tools)
    assert tools["create_order_draft"].annotations.read_only_hint is False
    assert tools["get_order"].annotations.read_only_hint is True
    assert tools["confirm_order"].annotations.idempotent_hint is True
    assert tools["simulate_order_payment_success"].annotations.destructive_hint is True
    create_properties = tools["create_order_draft"].model_dump(by_alias=True)[
        "inputSchema"
    ]["properties"]
    assert "unit_price" not in create_properties
    assert "price" not in create_properties


@pytest.mark.asyncio
async def test_mcp_order_database_errors_do_not_expose_local_paths(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "private" / "inventory.sqlite3"
    products = ProductRepository(database_path)
    orders = OrderRepository(products)

    def fail_lookup(_key, _request_hash) -> NoReturn:
        raise sqlite3.OperationalError(f"unable to open {database_path}")

    monkeypatch.setattr(orders, "find_created_order", fail_lookup)
    async with await NitroTestingModule.create(
        AppModule,
        overrides={
            ProductRepository: products,
            OrderRepository: orders,
            OllamaOrderParser: StubOrderParser(),
        },
    ) as harness:
        result = await harness.call_tool(
            "create_order_draft",
            {
                "order_text": "2 packs tea",
                "idempotency_key": CREATE_KEY,
            },
        )

    assert "private" not in result
    assert "inventory.sqlite3" not in result
    assert "order database operation failed" in result.lower()
