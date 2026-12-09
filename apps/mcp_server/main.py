import asyncio
import os
from pathlib import Path
from typing import Optional, Type

from nitrostack.core.app_config import resolve_http_port
from nitrostack.core.app_runtime import McpApplication
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp

from apps.api.payment_api import create_payment_api
from apps.mcp_server.app_module import AppModule
from apps.mcp_server.transport_security import (
    LocalTransportSecurityMiddleware,
    parse_public_hosts,
    parse_public_origins,
)


def configure_local_transport_security() -> None:
    """Pin HTTP transport configuration to the approved local development boundary."""
    nitrocloud_mode = (
        os.environ.get("VYAPAAR_NITROCLOUD_MODE", "").strip().lower() == "true"
    )
    default_host = "0.0.0.0" if nitrocloud_mode else "127.0.0.1"
    host = os.environ.get("HOST", default_host).strip() or default_host
    allowed_bind_hosts = (
        {"0.0.0.0", "127.0.0.1", "localhost"}
        if nitrocloud_mode
        else {"127.0.0.1", "localhost"}
    )
    if host not in allowed_bind_hosts:
        raise RuntimeError("Vyapaar Agent's MCP server must bind to a loopback host")

    if (
        nitrocloud_mode
        and not os.environ.get("PORT", "").strip()
        and not os.environ.get("MCP_SERVER_PORT", "").strip()
    ):
        os.environ["PORT"] = "8012"

    try:
        port = resolve_http_port()
    except ValueError as error:
        raise RuntimeError("Vyapaar Agent's MCP server port must be a valid integer") from error
    if not 1 <= port <= 65535:
        raise RuntimeError("Vyapaar Agent's MCP server port must be between 1 and 65535")

    os.environ.setdefault("MCP_TRANSPORT_TYPE", "http")
    os.environ["HOST"] = host if nitrocloud_mode else "127.0.0.1"
    os.environ["ENABLE_CORS"] = "false"
    try:
        public_hosts = sorted(parse_public_hosts(os.environ.get("VYAPAAR_PUBLIC_HOSTS")))
        public_origins = sorted(parse_public_origins(os.environ.get("VYAPAAR_PUBLIC_ORIGINS")))
    except ValueError as error:
        raise RuntimeError(f"Invalid public transport configuration: {error}") from error

    os.environ["MCP_ALLOWED_HOSTS"] = ",".join(
        (
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            *public_hosts,
        )
    )
    os.environ["MCP_ALLOWED_ORIGINS"] = ",".join(
        (
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:5174",
            "http://localhost:5173",
            "http://localhost:5174",
            *public_origins,
        )
    )


class LocalMcpApplication(McpApplication):
    def __init__(self, app_class: Type) -> None:
        super().__init__(app_class)
        if self.server_config.transport_type is None:
            self.server_config.transport_type = "http"

    def get_combined_app(
        self,
        *,
        max_sessions: Optional[int] = None,
        session_idle_timeout: Optional[float] = None,
        enable_cors: Optional[bool] = None,
        stateless: Optional[bool] = None,
        json_response: Optional[bool] = None,
    ) -> ASGIApp:
        application = super().get_combined_app(
            max_sessions=max_sessions,
            session_idle_timeout=session_idle_timeout,
            enable_cors=enable_cors,
            stateless=stateless,
            json_response=json_response,
        )
        dist_dir = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"
        index_html = dist_dir / "index.html"
        assets_dir = dist_dir / "assets"

        async def serve_spa_index(_request: Request) -> Response:
            if not index_html.is_file():
                return Response("Frontend build not found", status_code=404)
            return FileResponse(index_html, media_type="text/html")

        async def serve_health(_request: Request) -> Response:
            return JSONResponse({"status": "ok", "service": "vyapaar-agent"})

        lifespan = getattr(getattr(application, "router", None), "lifespan_context", None)
        combined_application = Starlette(
            routes=[
                Route("/health", endpoint=serve_health, methods=["GET", "HEAD"]),
                Route("/healthz", endpoint=serve_health, methods=["GET", "HEAD"]),
                Route("/ready", endpoint=serve_health, methods=["GET", "HEAD"]),
                Mount("/api", app=create_payment_api()),
                Mount("/assets", app=StaticFiles(directory=str(assets_dir), check_dir=False)),
                Route("/", endpoint=serve_spa_index, methods=["GET", "HEAD"]),
                Route("/order", endpoint=serve_spa_index, methods=["GET", "HEAD"]),
                Route("/order/", endpoint=serve_spa_index, methods=["GET", "HEAD"]),
                Route("/dashboard", endpoint=serve_spa_index, methods=["GET", "HEAD"]),
                Route("/dashboard/", endpoint=serve_spa_index, methods=["GET", "HEAD"]),
                Route("/pay", endpoint=serve_spa_index, methods=["GET", "HEAD"]),
                Route("/pay/{path:path}", endpoint=serve_spa_index, methods=["GET", "HEAD"]),
                Mount("/", app=application),
            ],
            lifespan=lifespan,
        )
        return LocalTransportSecurityMiddleware(
            combined_application, expected_port=resolve_http_port()
        )


async def main():
    configure_local_transport_security()
    app = LocalMcpApplication(AppModule)
    await app.start()


if __name__ == "__main__":
    asyncio.run(main())
