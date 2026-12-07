import hashlib
from pathlib import Path

import httpx
import pytest
from nitrostack.core.di import DIContainer

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.main import LocalMcpApplication, configure_local_transport_security


def test_default_product_repository_is_isolated_to_tmp_path() -> None:
    repo = ProductRepository()
    real_db = Path(__file__).resolve().parents[2] / "data" / "inventory.sqlite3"
    assert repo.database_path != real_db.resolve()
    assert "isolated_inventory.sqlite3" in str(repo.database_path)


@pytest.mark.asyncio
async def test_app_module_lifespan_never_writes_to_original_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_db = Path(__file__).resolve().parents[2] / "data" / "inventory.sqlite3"
    before_hash = hashlib.sha256(real_db.read_bytes()).hexdigest() if real_db.exists() else None

    for idx in range(2):
        DIContainer.get_instance()._instances.clear()
        db_path = tmp_path / f"app_{idx}.sqlite3"
        monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(db_path))
        monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
        monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "StrongPass!23")
        monkeypatch.setenv("HOST", "127.0.0.1")
        monkeypatch.setenv("PORT", "3000")
        configure_local_transport_security()

        app = LocalMcpApplication(AppModule).get_combined_app()
        inner = app.app
        async with inner.router.lifespan_context(inner):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://127.0.0.1:3000",
                headers={"Host": "127.0.0.1:3000", "Origin": "http://127.0.0.1:5173"},
            ) as client:
                login_res = await client.post(
                    "/api/auth/login",
                    json={"username": "owner", "password": "StrongPass!23"},
                )
                assert login_res.status_code == 200
                csrf = login_res.json()["csrf_token"]
                await client.post(
                    "/mcp",
                    headers={"Accept": "application/json, text/event-stream"},
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "iso-test", "version": "1.0"},
                        },
                    },
                )
                create_res = await client.post(
                    "/mcp",
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "X-CSRF-Token": csrf,
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "create_product",
                            "arguments": {
                                "name": f"Isolated-{idx}",
                                "sku": f"ISO-{idx}",
                                "unit_price": 10.0,
                                "unit": "pack",
                                "stock_quantity": 5,
                            },
                        },
                    },
                )
                assert f"ISO-{idx}" in create_res.text

        assert any(p.sku == f"ISO-{idx}" for p in ProductRepository(db_path).list_products())

    if real_db.exists():
        after_hash = hashlib.sha256(real_db.read_bytes()).hexdigest()
        assert after_hash == before_hash
