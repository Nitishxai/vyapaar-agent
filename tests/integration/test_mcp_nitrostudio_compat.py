from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.main import LocalMcpApplication, configure_local_transport_security


def _parse_mcp_body(resp) -> dict:
    ctype = resp.headers.get("content-type", "")
    if "text/event-stream" in ctype:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    return resp.json()


def test_nitrostudio_streamable_http_reconnect_and_19_tools(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "nitrostudio_compat.sqlite3"
    repo = ProductRepository(db_path)
    repo.create(
        ProductCreateInput(
            name="Maggi 2-Minute Noodles",
            sku="NS-MAGGI-1",
            unit_price=14.0,
            unit="pack",
            stock_quantity=30,
            low_stock_threshold=5,
        )
    )

    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(db_path))
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    monkeypatch.setenv("MCP_TRANSPORT_TYPE", "http")
    configure_local_transport_security()

    asgi_app = LocalMcpApplication(AppModule).get_combined_app()
    headers = {
        "Host": "127.0.0.1:3000",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    with TestClient(asgi_app) as client:
        assert client.get("/mcp/health", headers={"Host": "127.0.0.1:3000"}).status_code == 200

        # OAuth discovery returns structured JSON 404 (not 500)
        oauth = client.get("/.well-known/oauth-protected-resource", headers={"Host": "127.0.0.1:3000"})
        assert oauth.status_code == 404
        assert oauth.json()["error"] == "invalid_request"

        # Security boundaries remain enforced
        assert client.get("/mcp/health", headers={"Host": "evil.example.com"}).status_code == 421
        assert (
            client.post(
                "/mcp",
                headers={**headers, "Origin": "https://evil.example.com"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            ).status_code
            == 403
        )
        assert client.get("/sse", headers={"Host": "127.0.0.1:3000"}).status_code == 404
        assert client.post("/mcp/messages", headers=headers, json={}).status_code == 404

        # 5 consecutive initialize -> notifications/initialized -> tools/list -> tools/call cycles
        for cycle in range(1, 6):
            r_init = client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": cycle * 10 + 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "nitrostudio", "version": "1.0.0"},
                    },
                },
            )
            assert r_init.status_code == 200

            r_notif = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            )
            assert r_notif.status_code == 202

            r_list = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": cycle * 10 + 2, "method": "tools/list", "params": {}},
            )
            assert r_list.status_code == 200
            tools = _parse_mcp_body(r_list)["result"]["tools"]
            assert len(tools) == 19

            r_info = client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": cycle * 10 + 3,
                    "method": "tools/call",
                    "params": {"name": "get_server_info", "arguments": {}},
                },
            )
            assert r_info.status_code == 200

            r_chk = client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": cycle * 10 + 4,
                    "method": "tools/call",
                    "params": {"name": "check_stock", "arguments": {"sku": "NS-MAGGI-1"}},
                },
            )
            assert r_chk.status_code == 200
            chk_body = _parse_mcp_body(r_chk)
            assert chk_body["result"]["structuredContent"]["stock_quantity"] == 30
