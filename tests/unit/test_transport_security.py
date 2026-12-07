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
        "http://127.0.0.1:3000",
        "http://localhost:3000",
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
        "https://127.0.0.1:3000",
        "http://127.0.0.1:3000.evil",
        "http://localhost:3000/path",
        "http://127.0.0.1:3001",
    ],
)
def test_local_origin_rejects_wildcards_malformed_and_unapproved_origins(
    origin: str,
) -> None:
    assert not is_allowed_local_origin(origin)


def test_public_host_and_origin_parsers_accept_exact_entries() -> None:
    from apps.mcp_server.transport_security import (
        parse_public_hosts,
        parse_public_origins,
    )

    hosts = parse_public_hosts("Vyapaar.Example.com, shop.example.com")
    origins = parse_public_origins("https://Vyapaar.Example.com, https://shop.example.com")

    assert hosts == frozenset({"vyapaar.example.com", "shop.example.com"})
    assert origins == frozenset({"https://vyapaar.example.com", "https://shop.example.com"})
    assert is_allowed_local_host("vyapaar.example.com", expected_port=3000, public_hosts=hosts)
    assert not is_allowed_local_host("evil.example.com", expected_port=3000, public_hosts=hosts)
    assert is_allowed_local_origin("https://vyapaar.example.com", expected_port=3000, public_origins=origins)
    assert not is_allowed_local_origin("http://vyapaar.example.com", expected_port=3000, public_origins=origins)
    assert not is_allowed_local_origin("https://evil.example.com", expected_port=3000, public_origins=origins)


@pytest.mark.parametrize(
    "bad_host",
    [
        "*",
        "*.example.com",
        "vyapaar.example.com:*",
        "https://vyapaar.example.com",
        "vyapaar.example.com/path",
        "user@vyapaar.example.com",
        "vyapaar.example.com:8080",
        "vyapaar.example.com,",
    ],
)
def test_parse_public_hosts_rejects_wildcards_and_malformed_values(bad_host: str) -> None:
    from apps.mcp_server.transport_security import parse_public_hosts

    with pytest.raises(ValueError):
        parse_public_hosts(bad_host)


@pytest.mark.parametrize(
    "bad_origin",
    [
        "*",
        "https://*",
        "https://*.example.com",
        "http://vyapaar.example.com",
        "https://vyapaar.example.com/path",
        "https://vyapaar.example.com?a=1",
        "https://user:pass@vyapaar.example.com",
        "https://vyapaar.example.com:8443",
    ],
)
def test_parse_public_origins_rejects_wildcards_http_and_malformed_values(bad_origin: str) -> None:
    from apps.mcp_server.transport_security import parse_public_origins

    with pytest.raises(ValueError):
        parse_public_origins(bad_origin)
