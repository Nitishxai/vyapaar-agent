import pytest

from apps.mcp_server.transport_security import (
    is_allowed_local_host,
    is_allowed_local_origin,
)


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:3000", "localhost:3000", "LOCALHOST:3000"],
)
def test_local_host_accepts_only_expected_loopback_and_port(host: str) -> None:
    assert is_allowed_local_host(host, expected_port=3000)


@pytest.mark.parametrize(
    "host",
    [
        None,
        "",
        "*",
        "0.0.0.0:3000",
        "192.168.1.10:3000",
        "127.0.0.1:3000.evil",
        "localhost.evil:3000",
        "127.0.0.1:0",
        "127.0.0.1:65536",
        "127.0.0.1:3001",
        "localhost:*",
    ],
)
def test_local_host_rejects_malformed_or_unapproved_values(host: str | None) -> None:
    assert not is_allowed_local_host(host, expected_port=3000)


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5173",
        "http://localhost:5174",
    ],
)
def test_local_origin_accepts_missing_or_explicit_vite_origins(
    origin: str | None,
) -> None:
    assert is_allowed_local_origin(origin)


@pytest.mark.parametrize(
    "origin",
    [
        "",
        "*",
        "http://*",
        "http://127.0.0.1:5173.evil",
        "http://localhost.evil:5173",
        "https://localhost:5173",
        "http://127.0.0.1:5175",
        "http://localhost:0",
        "http://localhost:65536",
        "http://localhost:5173/path",
    ],
)
def test_local_origin_rejects_wildcards_malformed_and_unapproved_origins(
    origin: str,
) -> None:
    assert not is_allowed_local_origin(origin)
