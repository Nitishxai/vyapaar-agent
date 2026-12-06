import asyncio
import os
from typing import Optional

from nitrostack.core.app_config import resolve_http_port
from nitrostack.core.app_runtime import McpApplication
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.types import ASGIApp

from apps.api.payment_api import create_payment_api
from apps.mcp_server.app_module import AppModule
from apps.mcp_server.transport_security import LocalTransportSecurityMiddleware


def configure_local_transport_security() -> None:
    """Pin HTTP transport configuration to the approved local development boundary."""
    host = os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1"
    if host not in {"127.0.0.1", "localhost"}:
        raise RuntimeError("Vyapaar Agent's MCP server must bind to a loopback host")

    try:
        port = resolve_http_port()
    except ValueError as error:
        raise RuntimeError("Vyapaar Agent's MCP server port must be a valid integer") from error
    if not 1 <= port <= 65535:
        raise RuntimeError("Vyapaar Agent's MCP server port must be between 1 and 65535")

    os.environ["HOST"] = "127.0.0.1"
    os.environ["ENABLE_CORS"] = "false"
    os.environ["MCP_ALLOWED_HOSTS"] = (
        f"127.0.0.1:{port},localhost:{port}"
    )
    os.environ["MCP_ALLOWED_ORIGINS"] = ",".join(
        (
            "http://127.0.0.1:5173",
            "http://127.0.0.1:5174",
            "http://localhost:5173",
            "http://localhost:5174",
        )
    )


class LocalMcpApplication(McpApplication):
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
        combined_application = Starlette(
            routes=[
                Mount("/api", app=create_payment_api()),
                Mount("/", app=application),
            ]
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
