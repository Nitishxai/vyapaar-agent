import pytest
from mcp import types

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from nitrostack import NitroTestingModule


@pytest.mark.asyncio
async def test_inventory_tools_and_server_info_through_mcp(tmp_path) -> None:
    repository = ProductRepository(tmp_path / "inventory.sqlite3")
    async with await NitroTestingModule.create(
        AppModule, overrides={ProductRepository: repository}
    ) as harness:
        created = await harness.call_tool(
            "create_product",
            {
                "name": "Tea",
                "sku": "TEA-001",
                "unit_price": 5.5,
                "stock_quantity": 1,
                "low_stock_threshold": 2,
            },
        )
        assert created["sku"] == "TEA-001"
        product_id = created["product_id"]

        assert (await harness.call_tool("get_product", {"product_id": product_id}))[
            "is_low_stock"
        ]
        listed = await harness.call_tool("list_products", {})
        assert listed["count"] == 1
        low_stock = await harness.call_tool("get_low_stock_products", {})
        assert low_stock["products"][0]["product_id"] == product_id

        updated = await harness.call_tool(
            "update_product", {"product_id": product_id, "stock_quantity": 8}
        )
        assert updated["is_low_stock"] is False

        info = await harness.call_tool("get_server_info", {})
        assert info["application"] == "Vyapaar Agent"
        assert info["nitrostack_version"] == "0.5.0"

        handler = harness.app.mcp_server.request_handlers[types.ListToolsRequest]
        response = await handler(types.ListToolsRequest(method="tools/list"))
        tools = {item.name: item for item in response.root.tools}
        definitions = {
            name: item.model_dump(by_alias=True) for name, item in tools.items()
        }
        annotations = {
            name: item.annotations.model_dump(by_alias=True)
            for name, item in tools.items()
            if item.annotations is not None
        }
        assert (
            definitions["create_product"]["inputSchema"]["properties"]["stock_quantity"][
                "minimum"
            ]
            == 0
        )
        assert "outputSchema" in definitions["create_product"]
        assert annotations["get_product"]["readOnlyHint"] is True
        assert annotations["create_product"]["readOnlyHint"] is False
        assert annotations["update_product"]["idempotentHint"] is False
        assert annotations["delete_product"]["destructiveHint"] is True

        deleted = await harness.call_tool(
            "delete_product",
            {"product_id": product_id, "confirmation": "DELETE"},
        )
        assert deleted == {"deleted": True, "product_id": product_id}
