from __future__ import annotations

import os
import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from apps.mcp_server.system.auth_service import current_mcp_request_headers

_HOST_PATTERN = re.compile(r"(127\.0\.0\.1|localhost):([0-9]{1,5})", re.IGNORECASE)
_PUBLIC_HOSTNAME_PATTERN = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$",
    re.IGNORECASE,
)
_ALLOWED_VITE_ORIGINS = frozenset(
    {
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5173",
        "http://localhost:5174",
    }
)


def _validate_public_hostname(raw: str) -> str:
    candidate = raw.strip().lower()
    if not candidate or "*" in candidate:
        raise ValueError(f"Invalid public hostname: {raw!r}")
    if any(ch in candidate for ch in ("/", "?", "#", "@", ":", " ", "\t")):
        raise ValueError(f"Invalid public hostname: {raw!r}")
    if not _PUBLIC_HOSTNAME_PATTERN.fullmatch(candidate):
        raise ValueError(f"Invalid public hostname: {raw!r}")
    return candidate


def parse_public_hosts(raw: str | None) -> frozenset[str]:
    if raw is None or not raw.strip():
        return frozenset()
    hosts: set[str] = set()
    for part in raw.split(","):
        if not part.strip():
            raise ValueError("VYAPAAR_PUBLIC_HOSTS must not contain empty entries")
        hosts.add(_validate_public_hostname(part))
    return frozenset(hosts)


def parse_public_origins(raw: str | None) -> frozenset[str]:
    if raw is None or not raw.strip():
        return frozenset()
    origins: set[str] = set()
    for part in raw.split(","):
        candidate = part.strip()
        if not candidate or "*" in candidate:
            raise ValueError(f"Invalid public origin: {part!r}")
        parsed = urlsplit(candidate)
        if parsed.scheme != "https":
            raise ValueError(f"Public origin must use https: {part!r}")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError(f"Public origin must not contain credentials: {part!r}")
        if parsed.path or parsed.query or parsed.fragment:
            raise ValueError(f"Public origin must not contain path, query, or fragment: {part!r}")
        if ":" in parsed.netloc:
            raise ValueError(f"Public origin must not specify a non-default port: {part!r}")
        hostname = _validate_public_hostname(parsed.netloc)
        origins.add(f"https://{hostname}")
    return frozenset(origins)


def allowed_local_origins(
    expected_port: int,
    *,
    public_origins: Iterable[str] = (),
) -> frozenset[str]:
    base = _ALLOWED_VITE_ORIGINS
    if 1 <= expected_port <= 65535:
        base = base | {
            f"http://127.0.0.1:{expected_port}",
            f"http://localhost:{expected_port}",
        }
    return base | frozenset(origin.lower() for origin in public_origins)


def is_allowed_local_host(
    host: str | None,
    expected_port: int,
    *,
    public_hosts: Iterable[str] = (),
) -> bool:
    if host is None:
        return False

    match = _HOST_PATTERN.fullmatch(host)
    if match is not None:
        port = int(match.group(2))
        return 1 <= port <= 65535 and port == expected_port

    normalized_public = {item.lower() for item in public_hosts}
    host_lower = host.lower()
    if host_lower in normalized_public:
        return True
    if host_lower.endswith(":443") and host_lower[:-4] in normalized_public:
        return True
    return False


def is_allowed_local_origin(
    origin: str | None,
    *,
    expected_port: int = 3000,
    public_origins: Iterable[str] = (),
) -> bool:
    return origin is None or origin.lower() in allowed_local_origins(
        expected_port, public_origins=public_origins
    )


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
    def __init__(
        self,
        app: ASGIApp,
        *,
        expected_port: int,
        public_hosts: Iterable[str] | None = None,
        public_origins: Iterable[str] | None = None,
    ) -> None:
        self.app = app
        self.expected_port = expected_port
        self.public_hosts = (
            frozenset(_validate_public_hostname(h) for h in public_hosts)
            if public_hosts is not None
            else parse_public_hosts(os.environ.get("VYAPAAR_PUBLIC_HOSTS"))
        )
        self.public_origins = (
            parse_public_origins(",".join(public_origins))
            if public_origins is not None
            else parse_public_origins(os.environ.get("VYAPAAR_PUBLIC_ORIGINS"))
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = (scope.get("method") or "").upper()
        is_probe_route = method in {"GET", "HEAD"} and path in {
            "/health",
            "/healthz",
            "/ready",
            "/api/health",
        }
        hosts = _header_values(scope, b"host")
        if not is_probe_route and (
            len(hosts) != 1
            or not is_allowed_local_host(
                hosts[0], self.expected_port, public_hosts=self.public_hosts
            )
        ):
            await Response("Invalid Host header", status_code=421)(scope, receive, send)
            return

        origins = _header_values(scope, b"origin")
        if len(origins) > 1 or (
            origins
            and not is_allowed_local_origin(
                origins[0],
                expected_port=self.expected_port,
                public_origins=self.public_origins,
            )
        ):
            await Response("Invalid Origin header", status_code=403)(scope, receive, send)
            return

        if _is_legacy_sse_path(scope.get("path", "")):
            await Response("Legacy SSE transport is disabled", status_code=404)(
                scope, receive, send
            )
            return

        headers_dict = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        token = current_mcp_request_headers.set(headers_dict)
        try:
            await self.app(scope, receive, send)
        finally:
            current_mcp_request_headers.reset(token)
