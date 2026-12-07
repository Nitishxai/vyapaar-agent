import os
import sqlite3
from typing import NoReturn

import httpx
import pytest
from mcp import types

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import AuthService
from apps.mcp_server.main import LocalMcpApplication, configure_local_transport_security
from apps.mcp_server.transport_security import LocalTransportSecurityMiddleware
from nitrostack import NitroTestingModule


@pytest.mark.asyncio
async def test_mcp_database_errors_do_not_expose_filesystem_paths(tmp_path, monkeypatch) -> None:
    database_path = tmp_path / "private" / "inventory.sqlite3"
    repository = ProductRepository(database_path)

    def fail_list_products() -> NoReturn:
        raise sqlite3.OperationalError(f"unable to open database at {database_path}")

    monkeypatch.setattr(repository, "list_products", fail_list_products)
    async with await NitroTestingModule.create(
        AppModule, overrides={ProductRepository: repository}
    ) as harness:
        result = await harness.call_tool("list_products", {})

    assert result == (
        "The inventory database operation failed. "
        "Check local database access and retry."
    )
    assert str(database_path) not in result


@pytest.mark.asyncio
async def test_inventory_tools_and_server_info_through_mcp(tmp_path, monkeypatch) -> None:
    repository = ProductRepository(tmp_path / "inventory.sqlite3")
    auth_service = AuthService(AuthRepository(repository))
    monkeypatch.setattr(
        auth_service,
        "authorize_mcp_owner",
        lambda _ctx: {"owner_id": 1, "username": "owner", "role": "owner"},
    )
    async with await NitroTestingModule.create(
        AppModule,
        overrides={ProductRepository: repository, AuthService: auth_service},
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
        assert deleted == {"deleted": True, "product_id": product_id, "deactivated": False}


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "::"])
def test_local_transport_security_rejects_non_loopback_bind(
    monkeypatch, host: str
) -> None:
    monkeypatch.setenv("HOST", host)
    monkeypatch.setenv("PORT", "3000")

    with pytest.raises(RuntimeError, match="loopback"):
        configure_local_transport_security()


def test_local_mcp_application_wraps_nitrostack_http_app(monkeypatch) -> None:
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    application = LocalMcpApplication(AppModule).get_combined_app()

    assert isinstance(application, LocalTransportSecurityMiddleware)
    assert application.expected_port == 3000


@pytest.mark.asyncio
async def test_local_transport_security_checks_proxy_and_transport_boundaries(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("HOST", "localhost")
    monkeypatch.setenv("PORT", "3000")
    monkeypatch.setenv("ENABLE_CORS", "true")
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "attacker.example")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "https://attacker.example")
    configure_local_transport_security()

    assert os.environ["HOST"] == "127.0.0.1"
    assert os.environ["ENABLE_CORS"] == "false"
    assert os.environ["MCP_ALLOWED_HOSTS"] == "127.0.0.1:3000,localhost:3000"
    assert os.environ["MCP_ALLOWED_ORIGINS"] == (
        "http://127.0.0.1:3000,http://localhost:3000,"
        "http://127.0.0.1:5173,http://127.0.0.1:5174,"
        "http://localhost:5173,http://localhost:5174"
    )

    repository = ProductRepository(tmp_path / "inventory.sqlite3")
    async with await NitroTestingModule.create(
        AppModule, overrides={ProductRepository: repository}
    ) as harness:
        base_app = harness.app.get_combined_app()
        application = LocalTransportSecurityMiddleware(base_app, expected_port=3000)
        async with base_app.router.lifespan_context(base_app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=application),
                base_url="http://127.0.0.1:3000",
            ) as client:
                valid_proxy_requests = []
                for host, origin in (
                    ("127.0.0.1:3000", "http://127.0.0.1:5173"),
                    ("127.0.0.1:3000", "http://127.0.0.1:5174"),
                    ("localhost:3000", "http://localhost:5173"),
                    ("localhost:3000", "http://localhost:5174"),
                ):
                    valid_proxy_requests.append(
                        await client.get(
                            "/mcp/health",
                            headers={"Host": host, "Origin": origin},
                        )
                    )

                missing_origin = await client.get(
                    "/mcp/health", headers={"Host": "127.0.0.1:3000"}
                )
                missing_host_request = client.build_request(
                    "GET",
                    "/mcp/health",
                    headers={"Origin": "http://127.0.0.1:5173"},
                )
                missing_host_request.headers.pop("host", None)
                missing_host = await client.send(missing_host_request)

                bad_hosts = [
                    await client.get(
                        "/mcp/health",
                        headers={
                            "Host": host,
                            "Origin": "http://127.0.0.1:5173",
                        },
                    )
                    for host in (
                        "attacker.example:3000",
                        "127.0.0.1:3000.evil",
                        "127.0.0.1:0",
                        "localhost:65536",
                        "*",
                    )
                ]
                bad_origins = [
                    await client.get(
                        "/mcp/health",
                        headers={"Host": "127.0.0.1:3000", "Origin": origin},
                    )
                    for origin in (
                        "https://attacker.example",
                        "http://127.0.0.1:5173.evil",
                        "http://localhost.evil:5173",
                        "*",
                    )
                ]
                valid_mcp_request = await client.post(
                    "/mcp",
                    content="{}",
                    headers={
                        "Host": "127.0.0.1:3000",
                        "Origin": "http://127.0.0.1:5173",
                        "Content-Type": "application/json",
                    },
                )
                missing_origin_mcp_request = await client.post(
                    "/mcp",
                    content="{}",
                    headers={
                        "Host": "127.0.0.1:3000",
                        "Content-Type": "application/json",
                    },
                )
                bad_content_type = await client.post(
                    "/mcp",
                    content="{}",
                    headers={
                        "Origin": "http://127.0.0.1:5173",
                        "Content-Type": "text/plain",
                    },
                )
                legacy_sse_get = await client.get(
                    "/sse",
                    headers={
                        "Host": "127.0.0.1:3000",
                        "Origin": "http://127.0.0.1:5173",
                    },
                )
                legacy_sse_post = await client.post(
                    "/mcp/messages/",
                    content="{}",
                    headers={
                        "Host": "127.0.0.1:3000",
                        "Origin": "http://127.0.0.1:5173",
                        "Content-Type": "application/json",
                    },
                )

    assert all(response.status_code == 200 for response in valid_proxy_requests)
    assert missing_origin.status_code == 200
    assert missing_host.status_code == 421
    assert all(response.status_code == 421 for response in bad_hosts)
    assert all(response.status_code == 403 for response in bad_origins)
    assert valid_mcp_request.status_code not in {421, 403}
    assert missing_origin_mcp_request.status_code not in {421, 403}
    assert bad_content_type.status_code == 400
    assert all(
        "access-control-allow-origin" not in response.headers
        for response in bad_origins
    )
    assert legacy_sse_get.status_code == 404
    assert legacy_sse_post.status_code == 404
