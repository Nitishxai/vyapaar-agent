from __future__ import annotations

import json
from io import BytesIO
from urllib.error import URLError
from uuid import uuid4

import pytest

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput, ProductOutput
from apps.mcp_server.orders import order_parser
from apps.mcp_server.orders.order_parser import (
    OLLAMA_API_URL,
    OLLAMA_MODEL,
    OllamaOrderParser,
    OrderParserUnavailableError,
    parse_with_catalogue_fallback,
)
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import CreateOrderDraftInput, OrderInput
from apps.mcp_server.orders.order_service import OrderService


def _sample_products() -> list[ProductOutput]:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    return [
        ProductOutput(
            product_id=1,
            name="Maggi 2-Minute Noodles",
            sku="MAGGI-1",
            price_paise=1400,
            unit_price=14.0,
            unit="pack",
            stock_quantity=30,
            low_stock_threshold=5,
            is_low_stock=False,
            is_active=True,
            category="snacks",
            aliases=["maggi", "मैगी"],
            created_at=now,
            updated_at=now,
        ),
        ProductOutput(
            product_id=2,
            name="Parle-G Family Pack",
            sku="PARLE-1",
            price_paise=2000,
            unit_price=20.0,
            unit="pack",
            stock_quantity=40,
            low_stock_threshold=10,
            is_low_stock=False,
            is_active=True,
            category="snacks",
            aliases=["parle-g", "parle g", "बिस्कुट"],
            created_at=now,
            updated_at=now,
        ),
        ProductOutput(
            product_id=3,
            name="Basmati Rice 1kg",
            sku="RICE-1",
            price_paise=12500,
            unit_price=125.0,
            unit="kg",
            stock_quantity=25,
            low_stock_threshold=5,
            is_low_stock=False,
            is_active=True,
            category="grains",
            aliases=["chawal", "चावल"],
            created_at=now,
            updated_at=now,
        ),
    ]


class _DummyResponse(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_defaults_preserve_local_ollama_and_loopback_proxy_bypass(monkeypatch) -> None:
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    parser = OllamaOrderParser()
    assert parser.api_url == OLLAMA_API_URL
    assert parser.model == OLLAMA_MODEL
    assert parser._is_loopback is True

    called = {"no_proxy": False}

    def fake_no_proxy_open(req, timeout=45):
        called["no_proxy"] = True
        assert req.full_url == "http://127.0.0.1:11434/api/chat"
        body = json.loads(req.data.decode("utf-8"))
        assert body["model"] == "llama3.2:3b"
        return _DummyResponse(json.dumps({"message": {"content": json.dumps({"items": []})}}).encode("utf-8"))

    monkeypatch.setattr(order_parser._NO_PROXY_OPENER, "open", fake_no_proxy_open)
    parser.parse(OrderInput(order_text="2 packs Maggi"))
    assert called["no_proxy"] is True


def test_custom_ollama_base_url_and_model_and_proxy_behavior(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "https://ollama.example.com")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")
    parser = OllamaOrderParser()
    assert parser.api_url == "https://ollama.example.com/api/chat"
    assert parser.model == "qwen2.5:3b"
    assert parser._is_loopback is False

    seen = {}

    def fake_urlopen(req, timeout=45):
        seen["url"] = req.full_url
        seen["model"] = json.loads(req.data.decode("utf-8"))["model"]
        return _DummyResponse(json.dumps({"message": {"content": json.dumps({"items": []})}}).encode("utf-8"))

    monkeypatch.setattr(order_parser, "urlopen", fake_urlopen)
    parser.parse(OrderInput(order_text="2 packs Maggi"))
    assert seen["url"] == "https://ollama.example.com/api/chat"
    assert seen["model"] == "qwen2.5:3b"


def test_fallback_parses_hindi_hinglish_and_multiple_products() -> None:
    products = _sample_products()
    hinglish = parse_with_catalogue_fallback("2 packs Maggi aur 1 kg chawal", products)
    assert hinglish.status == "parsed"
    assert len(hinglish.items) == 2
    assert hinglish.items[0].quantity == 2 and hinglish.items[0].unit == "pack"
    assert hinglish.items[1].quantity == 1 and hinglish.items[1].unit == "kg"

    hindi = parse_with_catalogue_fallback("मुझे 2 पैकेट मैगी और 1 किलोग्राम चावल चाहिए", products)
    assert hindi.status == "parsed"
    assert len(hindi.items) == 2
    assert hindi.items[0].quantity == 2 and hindi.items[0].unit == "pack"
    assert hindi.items[1].quantity == 1 and hindi.items[1].unit == "kg"


def test_fallback_rejects_unknown_ambiguous_missing_qty_and_incompatible_units() -> None:
    products = _sample_products()
    # Unknown product
    assert parse_with_catalogue_fallback("2 packs UnknownSoap", products).status == "needs_clarification"
    assert parse_with_catalogue_fallback("2 packs Maggi aur 1 pack UnknownSoap", products).status == "needs_clarification"
    # Missing quantity / de do trap
    assert parse_with_catalogue_fallback("Maggi aur Parle-G de do", products).status == "needs_clarification"
    assert parse_with_catalogue_fallback("2 packs Maggi aur Parle-G", products).status == "needs_clarification"
    # Incompatible unit (Maggi is pack, not kg)
    assert parse_with_catalogue_fallback("2 kg Maggi", products).status == "needs_clarification"

    # Ambiguous product (two active products share 'dal')
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    ambig_products = [
        ProductOutput(product_id=10, name="Toor Dal", sku="DAL-1", price_paise=16000, unit_price=160.0, unit="kg", stock_quantity=10, low_stock_threshold=2, is_low_stock=False, is_active=True, category="pulses", aliases=["dal"], created_at=now, updated_at=now),
        ProductOutput(product_id=11, name="Moong Dal", sku="DAL-2", price_paise=14000, unit_price=140.0, unit="kg", stock_quantity=10, low_stock_threshold=2, is_low_stock=False, is_active=True, category="pulses", aliases=["dal"], created_at=now, updated_at=now),
    ]
    assert parse_with_catalogue_fallback("2 kg dal", ambig_products).status == "needs_clarification"


def test_order_service_falls_back_safely_when_ollama_unavailable(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "disposable.sqlite3"
    repo = ProductRepository(db_path)
    repo.create(ProductCreateInput(name="Maggi 2-Minute Noodles", sku="MAGGI-1", unit_price=14.0, unit="pack", stock_quantity=30, low_stock_threshold=5, aliases=["maggi"]))
    repo.create(ProductCreateInput(name="Parle-G Family Pack", sku="PARLE-1", unit_price=20.0, unit="pack", stock_quantity=40, low_stock_threshold=10, aliases=["parle-g"]))

    def unavailable(*args, **kwargs):
        raise URLError("connection refused")

    monkeypatch.setattr(order_parser._NO_PROXY_OPENER, "open", unavailable)
    svc = OrderService(OllamaOrderParser(), OrderRepository(repo))

    draft = svc.create_order_draft(CreateOrderDraftInput(order_text="2 packs Maggi aur 1 pack Parle-G", idempotency_key=uuid4()))
    assert draft.status == "draft"
    assert draft.order is not None
    assert draft.order.status == "draft"
    assert draft.order.total_paise == 4800

    uncertain = svc.create_order_draft(CreateOrderDraftInput(order_text="2 packs UnknownItem", idempotency_key=uuid4()))
    assert uncertain.status == "needs_clarification"
    assert uncertain.order is None
