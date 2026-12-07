import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.orders.order_parser import (
    OllamaOrderParser,
    OrderParserUnavailableError,
)
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import CreateOrderDraftInput, OrderInput
from apps.mcp_server.orders.order_service import OrderService


def _make_parser(items_json: list[dict] | None, *, raw_content: str | None = None) -> OllamaOrderParser:
    parser = OllamaOrderParser()
    if raw_content is not None:
        payload = json.dumps({"message": {"content": raw_content}}, ensure_ascii=False).encode("utf-8")
    else:
        payload = json.dumps(
            {"message": {"content": json.dumps({"items": items_json or []}, ensure_ascii=False)}},
            ensure_ascii=False,
        ).encode("utf-8")
    parser._request_model = lambda _text: payload  # type: ignore[method-assign]
    return parser


def _seed_catalogue(db_path: Path) -> tuple[ProductRepository, OrderRepository]:
    products = ProductRepository(db_path)
    orders = OrderRepository(products)
    products.create(ProductCreateInput(name="Basmati Rice", sku="RICE-1KG", unit_price=80.0, unit="kg", aliases=["चावल", "chawal", "rice"], stock_quantity=20, low_stock_threshold=5))
    products.create(ProductCreateInput(name="Maggi", sku="MAGGI-1", unit_price=15.0, unit="pack", aliases=["मैगी", "maggi"], stock_quantity=25, low_stock_threshold=5))
    products.create(ProductCreateInput(name="Soap", sku="SOAP-DZ", unit_price=120.0, unit="dozen", aliases=["साबुन", "sabun"], stock_quantity=10, low_stock_threshold=2))
    products.create(ProductCreateInput(name="Sugar", sku="SUGAR-1G", unit_price=0.05, unit="gram", aliases=["चीनी", "chini"], stock_quantity=5000, low_stock_threshold=500))
    products.create(ProductCreateInput(name="Mustard Oil", sku="OIL-1L", unit_price=180.0, unit="litre", aliases=["तेल", "oil"], stock_quantity=10, low_stock_threshold=2))
    products.create(ProductCreateInput(name="Biscuit", sku="BISC-1", unit_price=20.0, unit="pack", aliases=["बिस्कुट", "biscuit"], stock_quantity=30, low_stock_threshold=5))
    return products, orders


@pytest.mark.parametrize(
    ("order_text", "model_items", "expected_units", "expected_total_paise"),
    [
        (
            "मुझे 2 किलो चावल और 1 मैगी चाहिए",
            [
                {"product_text": "चावल", "quantity_text": "2", "unit_text": "किलो"},
                {"product_text": "मैगी", "quantity_text": "1", "unit_text": None},
            ],
            ["kg", None],
            17500,
        ),
        (
            "मुझे 1 पैकेट मैगी और 2 किलो चावल दो",
            [
                {"product_text": "मैगी", "quantity_text": "1", "unit_text": "पैकेट"},
                {"product_text": "चावल", "quantity_text": "2", "unit_text": "किलो"},
            ],
            ["pack", "kg"],
            17500,
        ),
        (
            "mujhe 2 kilo chawal aur 1 maggi chahiye",
            [
                {"product_text": "chawal", "quantity_text": "2", "unit_text": "kilo"},
                {"product_text": "maggi", "quantity_text": "1", "unit_text": None},
            ],
            ["kg", None],
            17500,
        ),
        (
            "2 kg rice and 1 Maggi",
            [
                {"product_text": "rice", "quantity_text": "2", "unit_text": "kg"},
                {"product_text": "Maggi", "quantity_text": "1", "unit_text": None},
            ],
            ["kg", None],
            17500,
        ),
        (
            "1 दर्जन साबुन",
            [{"product_text": "साबुन", "quantity_text": "1", "unit_text": "दर्जन"}],
            ["dozen"],
            12000,
        ),
        (
            "500 ग्राम चीनी",
            [{"product_text": "चीनी", "quantity_text": "500", "unit_text": "ग्राम"}],
            ["gram"],
            2500,
        ),
        (
            "2 लीटर तेल",
            [{"product_text": "तेल", "quantity_text": "2", "unit_text": "लीटर"}],
            ["litre"],
            36000,
        ),
        (
            "3 पैकेट बिस्कुट",
            [{"product_text": "बिस्कुट", "quantity_text": "3", "unit_text": "पैकेट"}],
            ["pack"],
            6000,
        ),
    ],
)
def test_hindi_hinglish_english_commands_parse_and_price_in_integer_paise(
    tmp_path: Path,
    order_text: str,
    model_items: list[dict],
    expected_units: list[str | None],
    expected_total_paise: int,
) -> None:
    db_path = tmp_path / "p04_valid.sqlite3"
    _, orders = _seed_catalogue(db_path)
    parser = _make_parser(model_items)

    draft = OrderService(parser, orders).create_order_draft(
        CreateOrderDraftInput(order_text=order_text, idempotency_key=uuid4())
    )
    assert draft.status == "draft"
    assert draft.order is not None
    assert [item.unit for item in draft.order.items] == expected_units
    assert draft.order.total_paise == expected_total_paise

    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_hindi_partial_matra_and_invalid_inputs_fail_closed_without_orders(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "p04_fail_closed.sqlite3"
    products, orders = _seed_catalogue(db_path)

    # 1. Partial Devanagari product match inside word ("चाव" in "चावल", "मैग" in "मैगी") must be rejected
    partial_parser = _make_parser([{"product_text": "चाव", "quantity_text": "2", "unit_text": "किलो"}])
    assert partial_parser.parse(OrderInput(order_text="2 किलो चावल")).status == "needs_clarification"

    partial_matra = _make_parser([{"product_text": "मैग", "quantity_text": "1", "unit_text": None}])
    assert partial_matra.parse(OrderInput(order_text="1 मैगी")).status == "needs_clarification"

    # 2. Invalid JSON from model fails closed
    bad_json_parser = _make_parser(None, raw_content="{not-valid-json")
    res_json = OrderService(bad_json_parser, orders).create_order_draft(
        CreateOrderDraftInput(order_text="2 किलो चावल", idempotency_key=uuid4())
    )
    assert res_json.status == "needs_clarification"

    # 3. Missing quantity in Hindi fails closed
    missing_qty_parser = _make_parser([])
    res_qty = OrderService(missing_qty_parser, orders).create_order_draft(
        CreateOrderDraftInput(order_text="चावल और 1 मैगी दो", idempotency_key=uuid4())
    )
    assert res_qty.status == "needs_clarification"

    # 4. Unknown product
    unknown_parser = _make_parser([{"product_text": "मक्खन", "quantity_text": "2", "unit_text": "पैकेट"}])
    res_unknown = OrderService(unknown_parser, orders).create_order_draft(
        CreateOrderDraftInput(order_text="2 पैकेट मक्खन", idempotency_key=uuid4())
    )
    assert res_unknown.status == "needs_clarification"
    assert res_unknown.unresolved_items[0].reason == "unknown"

    # 5. Misspelling
    typo_parser = _make_parser([{"product_text": "चावल्", "quantity_text": "2", "unit_text": "किलो"}])
    res_typo = OrderService(typo_parser, orders).create_order_draft(
        CreateOrderDraftInput(order_text="2 किलो चावल्", idempotency_key=uuid4())
    )
    assert res_typo.status == "needs_clarification"
    assert res_typo.unresolved_items[0].reason == "unknown"

    # 6. Incompatible unit ("2 लीटर चावल" when चावल is kg)
    incompat_parser = _make_parser([{"product_text": "चावल", "quantity_text": "2", "unit_text": "लीटर"}])
    res_incompat = OrderService(incompat_parser, orders).create_order_draft(
        CreateOrderDraftInput(order_text="2 लीटर चावल", idempotency_key=uuid4())
    )
    assert res_incompat.status == "needs_clarification"
    assert res_incompat.unresolved_items[0].reason == "incompatible_unit"

    # 7. Ambiguous catalogue match
    products.create(ProductCreateInput(name="Sona Rice", sku="RICE-SONA", unit_price=70.0, unit="kg", aliases=["चावल"], stock_quantity=10))
    ambig_parser = _make_parser([{"product_text": "चावल", "quantity_text": "2", "unit_text": "किलो"}])
    res_ambig = OrderService(ambig_parser, orders).create_order_draft(
        CreateOrderDraftInput(order_text="2 किलो चावल", idempotency_key=uuid4())
    )
    assert res_ambig.status == "needs_clarification"
    assert res_ambig.unresolved_items[0].reason == "ambiguous"

    # 8. Ollama offline
    offline_parser = OllamaOrderParser(api_url="http://127.0.0.1:19999/api/chat", timeout_seconds=1.0)
    with pytest.raises(OrderParserUnavailableError):
        OrderService(offline_parser, orders).create_order_draft(
            CreateOrderDraftInput(order_text="2 किलो चावल", idempotency_key=uuid4())
        )

    assert orders.count_orders() == 0
