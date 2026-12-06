from __future__ import annotations

import re

from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

_HOST_PATTERN = re.compile(r"(127\.0\.0\.1|localhost):([0-9]{1,5})", re.IGNORECASE)
_ALLOWED_VITE_ORIGINS = frozenset(
    {
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5173",
        "http://localhost:5174",
    }
)


def is_allowed_local_host(host: str | None, expected_port: int) -> bool:
    if host is None:
        return False

    match = _HOST_PATTERN.fullmatch(host)
    if match is None:
        return False

    port = int(match.group(2))
    return 1 <= port <= 65535 and port == expected_port


def is_allowed_local_origin(origin: str | None) -> bool:
    return origin is None or origin in _ALLOWED_VITE_ORIGINS


def _header_values(scope: Scope, name: bytes) -> list[str]:
    return [
        value.decode("latin-1")
        for key, value in scope.get("headers", [])
        if key.lower() == name
    ]


def _is_legacy_sse_path(path: str) -> bool:
    return (
        path == "/sse"
        or path.startswith("/sse/")
        or path == "/mcp/messages"
        or path.startswith("/mcp/messages/")
    )


class LocalTransportSecurityMiddleware:
    def __init__(self, app: ASGIApp, *, expected_port: int) -> None:
        self.app = app
        self.expected_port = expected_port

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        hosts = _header_values(scope, b"host")
        if len(hosts) != 1 or not is_allowed_local_host(hosts[0], self.expected_port):
            await Response("Invalid Host header", status_code=421)(scope, receive, send)
            return

        origins = _header_values(scope, b"origin")
        if len(origins) > 1 or (
            origins and not is_allowed_local_origin(origins[0])
        ):
            await Response("Invalid Origin header", status_code=403)(scope, receive, send)
            return

        if _is_legacy_sse_path(scope.get("path", "")):
            await Response("Legacy SSE transport is disabled", status_code=404)(
                scope, receive, send
            )
            return

        await self.app(scope, receive, send)
