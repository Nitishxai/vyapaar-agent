from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from nitrostack.testing import NitroTestingModule
from pydantic import ValidationError

from apps.mcp_server.main import AppModule
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import (
    CheckStockInput,
    ProductCreateInput,
    ProductUpdateInput,
    are_units_compatible,
    normalize_unit,
)
from apps.mcp_server.orders.order_repository import OrderRepository, OrderStateError
from apps.mcp_server.orders.order_schemas import ParsedOrderItem
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import AuthService


def test_product_aliases_hindi_hinglish_deduplication_and_sanitization(
    tmp_path: Path,
) -> None:
    repo = ProductRepository(tmp_path / "aliases.sqlite3")
    product = repo.create(
        ProductCreateInput(
            name="Basmati Rice",
            sku="RICE-5KG",
            unit_price=450.0,
            unit="kg",
            aliases=["Chawal", "chawal", "  चावल  ", "Basmati", "BASMATI"],
            stock_quantity=20,
            low_stock_threshold=5,
        )
    )
    assert product.aliases == ["Chawal", "चावल", "Basmati"]
    assert product.unit == "kg"
    assert product.is_active is True

    # Sanitization rejects HTML angle brackets
    with pytest.raises(ValidationError):
        ProductCreateInput(
            name="Bad",
            sku="BAD-ALIAS",
            unit_price=10.0,
            aliases=["<script>alert(1)</script>"],
            stock_quantity=1,
        )

    # Search by exact SKU, Hindi alias, Hinglish alias (case-insensitive)
    assert [p.product_id for p in repo.search_products("rice-5kg")] == [product.product_id]
    assert [p.product_id for p in repo.search_products("CHAWAL")] == [product.product_id]
    assert [p.product_id for p in repo.search_products("चावल")] == [product.product_id]


def test_canonical_units_and_incompatible_unit_rejection(tmp_path: Path) -> None:
    for raw, expected in [
        ("kg", "kg"),
        ("किलो", "kg"),
        ("g", "gram"),
        ("ltr", "litre"),
        ("ml", "ml"),
        ("pcs", "piece"),
        ("pkt", "pack"),
        ("dz", "dozen"),
    ]:
        assert normalize_unit(raw) == expected

    with pytest.raises(ValueError):
        normalize_unit("bushel")

    assert are_units_compatible("kg", "kg") is True
    assert are_units_compatible("gram", "kg") is False
    assert are_units_compatible("litre", "kg") is False

    products = ProductRepository(tmp_path / "units.sqlite3")
    orders = OrderRepository(products)
    products.create(
        ProductCreateInput(
            name="Mustard Oil",
            sku="OIL-1L",
            unit_price=180.0,
            unit="litre",
            aliases=["sarso tel", "सरसों तेल"],
            stock_quantity=12,
            low_stock_threshold=3,
        )
    )

    # Incompatible unit ('kg' requested for 'litre' product) is rejected, not converted
    bad_draft = orders.create_order_draft(
        items=[
            ParsedOrderItem(
                product_name="सरसों तेल",
                quantity=2,
                product_evidence="सरसों तेल",
                quantity_evidence="2",
                unit="kg",
                unit_evidence="kg",
            )
        ],
        idempotency_key=uuid4(),
        request_hash="bad-unit-1",
    )
    assert bad_draft.status == "needs_clarification"
    assert bad_draft.unresolved_items[0].reason == "incompatible_unit"

    # Compatible unit ('litre') succeeds via Hindi alias
    good_draft = orders.create_order_draft(
        items=[
            ParsedOrderItem(
                product_name="सरसों तेल",
                quantity=2,
                product_evidence="सरसों तेल",
                quantity_evidence="2",
                unit="litre",
                unit_evidence="litre",
            )
        ],
        idempotency_key=uuid4(),
        request_hash="good-unit-1",
    )
    assert good_draft.status == "draft"
    assert good_draft.order is not None
    assert good_draft.order.total_paise == 36000


def test_soft_delete_preserves_historical_orders_and_blocks_inactive_sales(
    tmp_path: Path,
) -> None:
    products = ProductRepository(tmp_path / "soft_delete.sqlite3")
    orders = OrderRepository(products)

    rice = products.create(
        ProductCreateInput(
            name="Atta",
            sku="ATTA-5KG",
            unit_price=220.0,
            unit="kg",
            aliases=["आटा", "gehu atta"],
            stock_quantity=15,
            low_stock_threshold=4,
        )
    )

    draft = orders.create_order_draft(
        items=[
            ParsedOrderItem(
                product_name="आटा",
                quantity=2,
                product_evidence="आटा",
                quantity_evidence="2",
                unit="kg",
                unit_evidence="kg",
            )
        ],
        idempotency_key=uuid4(),
        request_hash="atta-order-1",
    )
    assert draft.status == "draft" and draft.order is not None

    # Deleting a product referenced by an order soft-deletes it
    found, deactivated = products.delete_or_deactivate(rice.product_id)
    assert found is True
    assert deactivated is True
    reloaded = products.get(rice.product_id)
    assert reloaded is not None and reloaded.is_active is False

    # Historical order snapshot remains intact
    historical = orders.get_order(draft.order.order_id)
    assert historical.items[0].product_name == "Atta"
    assert historical.total_paise == 44000

    # Confirming an order containing an inactive product is blocked
    with pytest.raises(OrderStateError):
        orders.confirm_order(order_id=draft.order.order_id, idempotency_key=uuid4())

    # New order for inactive product is rejected
    new_draft = orders.create_order_draft(
        items=[
            ParsedOrderItem(
                product_name="gehu atta",
                quantity=1,
                product_evidence="gehu atta",
                quantity_evidence="1",
                unit="kg",
                unit_evidence="kg",
            )
        ],
        idempotency_key=uuid4(),
        request_hash="atta-order-2",
    )
    assert new_draft.status == "needs_clarification"
    assert new_draft.unresolved_items[0].reason == "inactive"

    # Reactivating allows new orders again
    reactivated = products.update(
        ProductUpdateInput(product_id=rice.product_id, is_active=True)
    )
    assert reactivated is not None and reactivated.is_active is True
    confirmed = orders.confirm_order(order_id=draft.order.order_id, idempotency_key=uuid4())
    assert confirmed.order is not None and confirmed.order.status == "confirmed"


@pytest.mark.asyncio
async def test_mcp_search_item_check_stock_and_auth_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    products = ProductRepository(tmp_path / "mcp_p03.sqlite3")
    auth_service = AuthService(AuthRepository(products))

    # Seed one product directly for read-only tool tests
    sugar = products.create(
        ProductCreateInput(
            name="Sugar",
            sku="SUGAR-1KG",
            unit_price=48.0,
            unit="kg",
            aliases=["चीनी", "chini"],
            stock_quantity=3,
            low_stock_threshold=5,
        )
    )

    async with await NitroTestingModule.create(
        AppModule,
        overrides={ProductRepository: products, AuthService: auth_service},
    ) as harness:
        # Unauthenticated mutation must fail (P0-01 preserved)
        unauth_result = await harness.call_tool(
            "create_product",
            {
                "name": "Salt",
                "sku": "SALT-1",
                "unit_price": 20.0,
                "stock_quantity": 5,
            },
        )
        assert unauth_result is None or "Owner authentication" in str(unauth_result)
        assert products.search_products("SALT-1") == []

        # search_item works for SKU, Hindi, Hinglish
        res_hi = await harness.call_tool("search_item", {"query": "चीनी"})
        assert res_hi["count"] == 1
        assert res_hi["products"][0]["product_id"] == sugar.product_id

        res_sku = await harness.call_tool("search_item", {"query": "sugar-1kg"})
        assert res_sku["count"] == 1

        # check_stock reports accurate quantity, unit, low-stock, and unit mismatch
        ok_stock = await harness.call_tool(
            "check_stock",
            {"sku": "SUGAR-1KG", "requested_quantity": 2, "requested_unit": "kg"},
        )
        assert ok_stock["unit"] == "kg"
        assert ok_stock["is_low_stock"] is True
        assert ok_stock["unit_compatible"] is True
        assert ok_stock["sufficient_stock"] is True

        bad_unit_stock = await harness.call_tool(
            "check_stock",
            {"query": "chini", "requested_quantity": 2, "requested_unit": "litre"},
        )
        assert bad_unit_stock["unit_compatible"] is False
        assert bad_unit_stock["sufficient_stock"] is False


def test_concurrent_inventory_updates_are_serialized(tmp_path: Path) -> None:
    repo = ProductRepository(tmp_path / "concurrent_inv.sqlite3")
    p = repo.create(
        ProductCreateInput(
            name="Dal",
            sku="DAL-1KG",
            unit_price=120.0,
            unit="kg",
            stock_quantity=10,
            low_stock_threshold=2,
        )
    )

    def _update(qty: int) -> int:
        res = repo.update(ProductUpdateInput(product_id=p.product_id, stock_quantity=qty))
        assert res is not None
        return res.stock_quantity

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_update, [11, 12, 13, 14, 15, 16, 17, 18]))
    assert len(results) == 8
    final = repo.get(p.product_id)
    assert final is not None and final.stock_quantity in range(11, 19)


def test_strict_unit_compatibility_rejects_piece_pack_kg_gram_and_litre_ml(
    tmp_path: Path,
) -> None:
    products = ProductRepository(tmp_path / "strict_units.sqlite3")
    orders = OrderRepository(products)

    products.create(
        ProductCreateInput(
            name="Soap", sku="SOAP-1", unit_price=30.0, unit="piece", stock_quantity=10
        )
    )
    products.create(
        ProductCreateInput(
            name="Flour", sku="FLOUR-1", unit_price=50.0, unit="kg", stock_quantity=10
        )
    )
    products.create(
        ProductCreateInput(
            name="Milk", sku="MILK-1", unit_price=60.0, unit="litre", stock_quantity=10
        )
    )
    products.create(
        ProductCreateInput(
            name="Bananas", sku="BAN-1", unit_price=72.0, unit="dozen", stock_quantity=10
        )
    )

    for prod_name, bad_unit in [
        ("Soap", "pack"),
        ("Flour", "gram"),
        ("Milk", "ml"),
        ("Bananas", "piece"),
    ]:
        res = orders.create_order_draft(
            items=[
                ParsedOrderItem(
                    product_name=prod_name,
                    quantity=2,
                    product_evidence=prod_name,
                    quantity_evidence="2",
                    unit=bad_unit,
                    unit_evidence=bad_unit,
                )
            ],
            idempotency_key=uuid4(),
            request_hash=f"strict-{prod_name}-{bad_unit}",
        )
        assert res.status == "needs_clarification"
        assert res.unresolved_items[0].reason == "incompatible_unit"

    ok = orders.create_order_draft(
        items=[
            ParsedOrderItem(
                product_name="Bananas",
                quantity=2,
                product_evidence="Bananas",
                quantity_evidence="2",
                unit="dozen",
                unit_evidence="dozen",
            )
        ],
        idempotency_key=uuid4(),
        request_hash="strict-dozen-ok",
    )
    assert ok.status == "draft"
    assert ok.order is not None
    assert ok.order.total_paise == 14400


def test_product_category_crud_filtering_search_and_validation(tmp_path: Path) -> None:
    repo = ProductRepository(tmp_path / "categories.sqlite3")
    tea = repo.create(
        ProductCreateInput(
            name="Assam Tea",
            sku="TEA-ASSAM",
            unit_price=140.0,
            stock_quantity=20,
            category="Beverages",
        )
    )
    rice = repo.create(
        ProductCreateInput(
            name="Basmati Rice",
            sku="RICE-BAS",
            unit_price=120.0,
            stock_quantity=10,
            category="Grains",
        )
    )
    salt = repo.create(
        ProductCreateInput(
            name="Table Salt",
            sku="SALT-1KG",
            unit_price=25.0,
            stock_quantity=30,
        )
    )
    assert tea.category == "Beverages"
    assert rice.category == "Grains"
    assert salt.category == "general"

    beverages = repo.list_products(category="beverages")
    assert [p.sku for p in beverages] == ["TEA-ASSAM"]

    updated = repo.update(
        ProductUpdateInput(product_id=salt.product_id, category="Pantry Staples")
    )
    assert updated is not None
    assert updated.category == "Pantry Staples"

    search_hits = repo.search_products("Pantry")
    assert [p.sku for p in search_hits] == ["SALT-1KG"]

    for bad_category in ("", "   ", "<script>", "x" * 61):
        with pytest.raises(ValidationError):
            ProductCreateInput(
                name="Bad",
                sku="BAD-CAT",
                unit_price=10.0,
                stock_quantity=1,
                category=bad_category,
            )
