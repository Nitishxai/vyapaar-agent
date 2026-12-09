from pathlib import Path

import httpx
import pytest

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.main import LocalMcpApplication, configure_local_transport_security


@pytest.mark.asyncio
async def test_combined_app_lifespan_initializes_mcp_and_fastapi_routes(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "startup.sqlite3"))
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "StrongPass!23")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner_starlette = app.app
    lifespan_ctx = inner_starlette.router.lifespan_context

    async with lifespan_ctx(inner_starlette):
        transport = httpx.ASGITransport(app=app)
        headers = {
            "Host": "127.0.0.1:3000",
            "Origin": "http://127.0.0.1:5173",
        }
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:3000", headers=headers
        ) as client:
            health = await client.get("/mcp/health")
            assert health.status_code == 200

            init_res = await client.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "startup-test", "version": "1.0"},
                    },
                },
            )
            assert init_res.status_code == 200

            unauth_summary = await client.get("/api/dashboard/summary")
            assert unauth_summary.status_code == 401
            login_res = await client.post(
                "/api/auth/login",
                json={"username": "owner", "password": "StrongPass!23"},
            )
            assert login_res.status_code == 200
            summary = await client.get("/api/dashboard/summary")
            assert summary.status_code == 200
            assert summary.json()["total_orders"] == 0


def test_default_transport_is_http_and_explicit_stdio_is_preserved(monkeypatch) -> None:
    monkeypatch.delenv("MCP_TRANSPORT_TYPE", raising=False)
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")

    configure_local_transport_security()

    assert __import__("os").environ["MCP_TRANSPORT_TYPE"] == "http"
    app = LocalMcpApplication(AppModule)
    assert app.server_config.transport_type == "http"

    monkeypatch.setenv("MCP_TRANSPORT_TYPE", "stdio")
    configure_local_transport_security()
    assert __import__("os").environ["MCP_TRANSPORT_TYPE"] == "stdio"


@pytest.mark.asyncio
async def test_start_uses_http_by_default_and_stdio_when_requested(monkeypatch) -> None:
    monkeypatch.delenv("MCP_TRANSPORT_TYPE", raising=False)
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule)
    served = {}

    class FakeServer:
        def __init__(self, config) -> None:
            served["host"] = config.host
            served["port"] = config.port
            served["app"] = config.app

        async def serve(self) -> None:
            served["served"] = True

    monkeypatch.setattr("uvicorn.Server", FakeServer)
    await app.start()

    assert served["served"] is True
    assert served["host"] == "127.0.0.1"
    assert served["port"] == 3000

    monkeypatch.setenv("MCP_TRANSPORT_TYPE", "stdio")
    stdio_called = False

    async def fake_run_stdio() -> None:
        nonlocal stdio_called
        stdio_called = True

    monkeypatch.setattr(app, "_run_stdio", fake_run_stdio)
    await app.start()
    assert stdio_called is True


@pytest.mark.asyncio
async def test_auth_session_returns_401_without_authentication(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "auth_session.sqlite3"))
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "StrongPass!23")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner_starlette = app.app
    lifespan_ctx = inner_starlette.router.lifespan_context

    async with lifespan_ctx(inner_starlette):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:3000",
            headers={"Host": "127.0.0.1:3000"},
        ) as client:
            res = await client.get("/api/auth/session")
            assert res.status_code == 401


@pytest.mark.asyncio
async def test_production_frontend_serving_and_route_isolation(
    tmp_path, monkeypatch
) -> None:
    dist_dir = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"
    assets_dir = dist_dir / "assets"
    js_assets = sorted(assets_dir.glob("*.js"))
    assert js_assets, "Expected built JS asset in apps/web/dist/assets"
    asset_name = js_assets[0].name

    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "frontend.sqlite3"))
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "StrongPass!23")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner_starlette = app.app
    lifespan_ctx = inner_starlette.router.lifespan_context

    async with lifespan_ctx(inner_starlette):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:3000",
            headers={"Host": "127.0.0.1:3000"},
        ) as client:
            for route in ("/", "/order", "/dashboard", "/pay/sim_123"):
                res = await client.get(route)
                assert res.status_code == 200, route
                assert "text/html" in res.headers.get("content-type", "")
                assert '<div id="root"></div>' in res.text

            asset_res = await client.get(f"/assets/{asset_name}")
            assert asset_res.status_code == 200
            assert len(asset_res.content) > 0

            health_res = await client.get("/mcp/health")
            assert health_res.status_code == 200

            auth_res = await client.get("/api/auth/session")
            assert auth_res.status_code == 401

            unknown_api = await client.get("/api/does-not-exist")
            assert unknown_api.status_code == 404
            assert '<div id="root"></div>' not in unknown_api.text

            for sensitive_path in (
                "/.env",
                "/data/inventory.sqlite3",
                "/apps/mcp_server/main.py",
                "/assets/../../.env",
            ):
                blocked = await client.get(sensitive_path)
                assert blocked.status_code == 404
                assert '<div id="root"></div>' not in blocked.text

            bad_host = await client.get("/", headers={"Host": "evil.example:3000"})
            assert bad_host.status_code == 421

            bad_origin = await client.get(
                "/",
                headers={"Host": "127.0.0.1:3000", "Origin": "http://evil.example"},
            )
            assert bad_origin.status_code == 403


@pytest.mark.asyncio
async def test_same_origin_post_and_csrf_enforcement_on_port_3000(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "same_origin.sqlite3"))
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "StrongPass!23")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner_starlette = app.app
    lifespan_ctx = inner_starlette.router.lifespan_context

    async with lifespan_ctx(inner_starlette):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:3000",
        ) as client:
            for host, origin in (
                ("127.0.0.1:3000", "http://127.0.0.1:3000"),
                ("localhost:3000", "http://localhost:3000"),
                ("127.0.0.1:3000", "http://127.0.0.1:5173"),
                ("localhost:3000", "http://localhost:5174"),
            ):
                get_res = await client.get(
                    "/mcp/health", headers={"Host": host, "Origin": origin}
                )
                assert get_res.status_code == 200

                mcp_post = await client.post(
                    "/mcp",
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Accept": "application/json, text/event-stream",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "same-origin-test", "version": "1.0"},
                        },
                    },
                )
                assert mcp_post.status_code == 200

            ext_origin = await client.post(
                "/api/auth/login",
                headers={"Host": "127.0.0.1:3000", "Origin": "https://evil.example"},
                json={"username": "owner", "password": "StrongPass!23"},
            )
            assert ext_origin.status_code == 403

            bad_host = await client.get(
                "/",
                headers={"Host": "evil.example:3000", "Origin": "http://127.0.0.1:3000"},
            )
            assert bad_host.status_code == 421

            same_origin_headers = {
                "Host": "127.0.0.1:3000",
                "Origin": "http://127.0.0.1:3000",
            }
            login_res = await client.post(
                "/api/auth/login",
                headers=same_origin_headers,
                json={"username": "owner", "password": "StrongPass!23"},
            )
            assert login_res.status_code == 200
            csrf_token = login_res.json()["csrf_token"]

            missing_csrf = await client.post(
                "/api/auth/logout",
                headers=same_origin_headers,
            )
            assert missing_csrf.status_code == 403

            valid_csrf = await client.post(
                "/api/auth/logout",
                headers={**same_origin_headers, "X-CSRF-Token": csrf_token},
            )
            assert valid_csrf.status_code == 200


@pytest.mark.asyncio
async def test_public_tunnel_host_origin_and_secure_cookies(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "tunnel.sqlite3"))
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "StrongPass!23")
    monkeypatch.setenv("VYAPAAR_COOKIE_SECURE", "true")
    monkeypatch.setenv("VYAPAAR_PUBLIC_HOSTS", "vyapaar.example.com")
    monkeypatch.setenv("VYAPAAR_PUBLIC_ORIGINS", "https://vyapaar.example.com")
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner_starlette = app.app
    lifespan_ctx = inner_starlette.router.lifespan_context

    async with lifespan_ctx(inner_starlette):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="https://vyapaar.example.com",
        ) as client:
            public_headers = {
                "Host": "vyapaar.example.com",
                "Origin": "https://vyapaar.example.com",
            }
            health = await client.get("/mcp/health", headers=public_headers)
            assert health.status_code == 200

            bad_host = await client.get(
                "/mcp/health",
                headers={"Host": "unknown.example.com", "Origin": "https://vyapaar.example.com"},
            )
            assert bad_host.status_code == 421

            bad_origin = await client.post(
                "/api/auth/login",
                headers={"Host": "vyapaar.example.com", "Origin": "https://unknown.example.com"},
                json={"username": "owner", "password": "StrongPass!23"},
            )
            assert bad_origin.status_code == 403

            login_res = await client.post(
                "/api/auth/login",
                headers=public_headers,
                json={"username": "owner", "password": "StrongPass!23"},
            )
            assert login_res.status_code == 200
            set_cookies = [v.lower() for v in login_res.headers.get_list("set-cookie")]
            session_cookie = next(c for c in set_cookies if c.startswith("vyapaar_owner_session="))
            csrf_cookie = next(c for c in set_cookies if c.startswith("vyapaar_csrf_token="))
            assert "httponly" in session_cookie
            assert "secure" in session_cookie
            assert "samesite=lax" in session_cookie
            assert "secure" in csrf_cookie
            assert "samesite=lax" in csrf_cookie

            csrf_token = login_res.json()["csrf_token"]
            missing_csrf = await client.post("/api/auth/logout", headers=public_headers)
            assert missing_csrf.status_code == 403

            valid_csrf = await client.post(
                "/api/auth/logout",
                headers={**public_headers, "X-CSRF-Token": csrf_token},
            )
            assert valid_csrf.status_code == 200


def test_wildcard_public_configuration_fails_closed(monkeypatch) -> None:
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    monkeypatch.setenv("VYAPAAR_PUBLIC_HOSTS", "*.example.com")
    monkeypatch.delenv("VYAPAAR_PUBLIC_ORIGINS", raising=False)
    with pytest.raises(RuntimeError):
        configure_local_transport_security()

    monkeypatch.delenv("VYAPAAR_PUBLIC_HOSTS", raising=False)
    monkeypatch.setenv("VYAPAAR_PUBLIC_ORIGINS", "https://*.example.com")
    with pytest.raises(RuntimeError):
        configure_local_transport_security()


@pytest.mark.asyncio
async def test_public_tunnel_serves_frontend_assets_api_mcp_and_blocks_sensitive_paths(
    tmp_path, monkeypatch
) -> None:
    dist_dir = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"
    assets_dir = dist_dir / "assets"
    js_assets = sorted(assets_dir.glob("*.js"))
    assert js_assets, "Expected built JS asset in apps/web/dist/assets"
    asset_name = js_assets[0].name

    public_host = "shop-preview.trycloudflare.com"
    public_origin = f"https://{public_host}"

    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "quick_tunnel.sqlite3"))
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "StrongPass!23")
    monkeypatch.setenv("VYAPAAR_COOKIE_SECURE", "true")
    monkeypatch.setenv("VYAPAAR_PUBLIC_HOSTS", public_host)
    monkeypatch.setenv("VYAPAAR_PUBLIC_ORIGINS", public_origin)
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "3000")
    configure_local_transport_security()

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner_starlette = app.app
    lifespan_ctx = inner_starlette.router.lifespan_context

    async with lifespan_ctx(inner_starlette):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url=public_origin,
        ) as client:
            headers = {"Host": public_host, "Origin": public_origin}

            for route in ("/", "/order", "/dashboard", "/pay/sim_123"):
                res = await client.get(route, headers=headers)
                assert res.status_code == 200, route
                assert '<div id="root"></div>' in res.text

            asset_res = await client.get(f"/assets/{asset_name}", headers=headers)
            assert asset_res.status_code == 200
            assert len(asset_res.content) > 0

            health_res = await client.get("/mcp/health", headers=headers)
            assert health_res.status_code == 200

            mcp_init = await client.post(
                "/mcp",
                headers={**headers, "Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "quick-tunnel-test", "version": "1.0"},
                    },
                },
            )
            assert mcp_init.status_code == 200

            auth_res = await client.get("/api/auth/session", headers=headers)
            assert auth_res.status_code == 401

            for sensitive in (
                "/.env",
                "/data/inventory.sqlite3",
                "/data/backups/inventory.pre_cleanup.bak.sqlite3",
                "/apps/mcp_server/main.py",
            ):
                blocked = await client.get(sensitive, headers=headers)
                assert blocked.status_code == 404
                assert '<div id="root"></div>' not in blocked.text


def test_nitrocloud_mode_allows_0000_only_when_explicitly_enabled(monkeypatch) -> None:
    monkeypatch.delenv("VYAPAAR_NITROCLOUD_MODE", raising=False)
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "3000")
    with pytest.raises(RuntimeError, match="loopback"):
        configure_local_transport_security()

    monkeypatch.setenv("VYAPAAR_NITROCLOUD_MODE", "true")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "3000")
    monkeypatch.setenv("MCP_TRANSPORT_TYPE", "http")
    monkeypatch.setenv("VYAPAAR_PUBLIC_HOSTS", "vyapaar.nitrocloud.app")
    monkeypatch.setenv("VYAPAAR_PUBLIC_ORIGINS", "https://vyapaar.nitrocloud.app")
    configure_local_transport_security()

    import os
    assert os.environ["HOST"] == "0.0.0.0"
    assert os.environ["MCP_TRANSPORT_TYPE"] == "http"
    assert "vyapaar.nitrocloud.app" in os.environ["MCP_ALLOWED_HOSTS"]
    assert "https://vyapaar.nitrocloud.app" in os.environ["MCP_ALLOWED_ORIGINS"]


def test_root_main_delegates_to_apps_mcp_server_main() -> None:
    import main as root_main
    from apps.mcp_server import main as server_main

    assert root_main.main is server_main.main


@pytest.mark.asyncio
async def test_nitrocloud_mode_defaults_port_to_8012_and_honors_platform_port(
    monkeypatch,
) -> None:
    import os

    monkeypatch.setenv("VYAPAAR_NITROCLOUD_MODE", "true")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("MCP_SERVER_PORT", raising=False)
    configure_local_transport_security()

    assert os.environ["HOST"] == "0.0.0.0"
    assert os.environ["PORT"] == "8012"

    app = LocalMcpApplication(AppModule)
    served = {}

    class FakeServer:
        def __init__(self, config) -> None:
            served["host"] = config.host
            served["port"] = config.port

        async def serve(self) -> None:
            served["served"] = True

    monkeypatch.setattr("uvicorn.Server", FakeServer)
    await app.start()
    assert served == {"host": "0.0.0.0", "port": 8012, "served": True}

    monkeypatch.setenv("PORT", "9090")
    configure_local_transport_security()
    served.clear()
    await app.start()
    assert served == {"host": "0.0.0.0", "port": 9090, "served": True}


@pytest.mark.asyncio
async def test_readiness_endpoints_return_200_without_ollama_and_accept_probe_host(
    tmp_path, monkeypatch
) -> None:
    from apps.mcp_server.transport_security import is_allowed_local_host

    monkeypatch.setenv("VYAPAAR_INVENTORY_DB_PATH", str(tmp_path / "readiness.sqlite3"))
    monkeypatch.setenv("VYAPAAR_NITROCLOUD_MODE", "true")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("MCP_SERVER_PORT", raising=False)
    monkeypatch.setenv("VYAPAAR_PUBLIC_HOSTS", "vyapaar.nitrocloud.app")
    monkeypatch.setenv("VYAPAAR_PUBLIC_ORIGINS", "https://vyapaar.nitrocloud.app")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:1")
    configure_local_transport_security()

    assert is_allowed_local_host(
        "vyapaar.nitrocloud.app:443",
        expected_port=8012,
        public_hosts=["vyapaar.nitrocloud.app"],
    )

    app = LocalMcpApplication(AppModule).get_combined_app()
    inner_starlette = app.app
    lifespan_ctx = inner_starlette.router.lifespan_context

    async with lifespan_ctx(inner_starlette):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8012",
        ) as client:
            for path in ("/health", "/healthz", "/ready", "/api/health"):
                res = await client.get(path, headers={"Host": "10.244.1.15:8012"})
                assert res.status_code == 200, path
                assert res.json()["status"] == "ok"

            mcp_health = await client.get(
                "/mcp/health",
                headers={"Host": "vyapaar.nitrocloud.app"},
            )
            assert mcp_health.status_code == 200
