from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
import sqlite3

import pytest
from pydantic import ValidationError

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import (
    ProductCreateInput,
    ProductUpdateInput,
)
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import ParsedOrderItem
from apps.mcp_server.system.db_admin import (
    DatabaseAdminError,
    backup_database,
    reset_development_database,
    restore_database,
    seed_development_data,
)
from apps.mcp_server.system.migrations import (
    CURRENT_SCHEMA_VERSION,
    paise_to_rupees_float,
    price_to_paise,
    run_migrations,
    verify_database_integrity,
)


def test_price_to_paise_exact_decimal_conversion() -> None:
    assert price_to_paise(19.99) == 1999
    assert price_to_paise("19.99") == 1999
    assert price_to_paise(0.01) == 1
    assert price_to_paise(0) == 0
    assert price_to_paise(999999.99) == 99_999_999
    assert paise_to_rupees_float(1999) == 19.99
    assert paise_to_rupees_float(1) == 0.01


@pytest.mark.parametrize("bad_price", [-0.01, -100, 19.999, "12.345", float("nan"), float("inf")])
def test_price_to_paise_rejects_invalid_and_three_decimal_prices(bad_price: object) -> None:
    with pytest.raises(ValueError):
        price_to_paise(bad_price)


def test_product_repository_stores_authoritative_price_paise_and_matches_orders(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "paise.sqlite3"
    product_repo = ProductRepository(db_path)
    order_repo = OrderRepository(product_repo)

    # Create using unit_price
    p1 = product_repo.create(
        ProductCreateInput(
            name="Ghee",
            sku="GHEE-1999",
            unit_price=19.99,
            stock_quantity=10,
            low_stock_threshold=2,
        )
    )
    assert p1.price_paise == 1999
    assert p1.unit_price == 19.99

    # Create using price_paise directly
    p2 = product_repo.create(
        ProductCreateInput(
            name="Saffron",
            sku="SAFF-0001",
            price_paise=1,
            stock_quantity=5,
            low_stock_threshold=1,
        )
    )
    assert p2.price_paise == 1
    assert p2.unit_price == 0.01

    # Mismatched unit_price and price_paise rejected
    with pytest.raises(ValidationError):
        ProductCreateInput(
            name="Bad",
            sku="BAD-1",
            unit_price=19.99,
            price_paise=2000,
            stock_quantity=1,
        )

    # 3-decimal unit_price rejected
    with pytest.raises(ValidationError):
        ProductCreateInput(
            name="BadDec",
            sku="BAD-2",
            unit_price=19.999,
            stock_quantity=1,
        )

    # Update via price_paise
    updated = product_repo.update(
        ProductUpdateInput(product_id=p1.product_id, price_paise=2550)
    )
    assert updated is not None
    assert updated.price_paise == 2550
    assert updated.unit_price == 25.5

    # Order draft uses authoritative price_paise
    draft = order_repo.create_order_draft(
        items=[
            ParsedOrderItem(product_name="Ghee", quantity=3, product_evidence="Ghee", quantity_evidence="3", unit=None, unit_evidence=None),
            ParsedOrderItem(product_name="Saffron", quantity=2, product_evidence="Saffron", quantity_evidence="2", unit=None, unit_evidence=None),
        ],
        idempotency_key=uuid4(),
        request_hash="paise-order-1",
    )
    assert draft.status == "draft"
    assert draft.order is not None
    assert draft.order.total_paise == (3 * 2550) + (2 * 1)
    assert [item.unit_price_paise for item in draft.order.items] == [2550, 1]


def test_migrations_idempotent_concurrent_and_foreign_keys_enabled(tmp_path: Path) -> None:
    db_path = tmp_path / "migrated.sqlite3"
    assert run_migrations(db_path) == CURRENT_SCHEMA_VERSION
    assert run_migrations(db_path) == CURRENT_SCHEMA_VERSION

    # Concurrent migrations should all succeed cleanly
    with ThreadPoolExecutor(max_workers=4) as pool:
        versions = list(pool.map(lambda _: run_migrations(db_path), range(8)))
    assert all(v == CURRENT_SCHEMA_VERSION for v in versions)

    integrity = verify_database_integrity(db_path)
    assert integrity["user_version"] == CURRENT_SCHEMA_VERSION
    assert integrity["integrity_check"] == "ok"
    assert integrity["foreign_key_errors"] == []

    repo = ProductRepository(db_path)
    with repo._connection() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migration_rolls_back_on_legacy_invalid_price(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_bad.sqlite3"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE products (
                product_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                sku TEXT NOT NULL COLLATE NOCASE UNIQUE,
                unit_price REAL NOT NULL,
                stock_quantity INTEGER NOT NULL,
                low_stock_threshold INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO products
                (name, sku, unit_price, stock_quantity, low_stock_threshold, created_at, updated_at)
            VALUES ('Bad', 'BAD-1', -5.0, 1, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """
        )
        conn.commit()

    with pytest.raises(ValueError):
        run_migrations(db_path)

    with sqlite3.connect(db_path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        columns = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    assert version == 0
    assert "price_paise" not in columns


def test_upgrade_disposable_copy_of_real_database(tmp_path: Path) -> None:
    real_db = Path(__file__).resolve().parents[2] / "data" / "inventory.sqlite3"
    if not real_db.exists():
        pytest.skip("data/inventory.sqlite3 not present in workspace")

    disposable_copy = tmp_path / "inventory_copy.sqlite3"
    backup_database(real_db, disposable_copy)

    with sqlite3.connect(disposable_copy) as conn:
        before_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]

    version = run_migrations(disposable_copy)
    assert version == CURRENT_SCHEMA_VERSION

    integrity = verify_database_integrity(disposable_copy)
    assert integrity["integrity_check"] == "ok"
    assert integrity["foreign_key_errors"] == []

    with sqlite3.connect(disposable_copy) as conn:
        after_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        null_paise = conn.execute(
            "SELECT COUNT(*) FROM products WHERE price_paise IS NULL"
        ).fetchone()[0]
    assert after_count == before_count
    assert null_paise == 0


def test_db_admin_backup_restore_seed_and_reset_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "admin.sqlite3"
    seeded = seed_development_data(db_path)
    assert len(seeded) >= 1
    # Idempotent second seed
    assert seed_development_data(db_path) == []

    backup_path = tmp_path / "backups" / "admin.bak.sqlite3"
    backup_info = backup_database(db_path, backup_path)
    assert Path(str(backup_info["backup_path"])).exists()
    assert int(backup_info["size_bytes"]) > 0

    # Refuses reset without allow_reset=True
    with pytest.raises(DatabaseAdminError):
        reset_development_database(db_path)

    # Refuses reset without VYAPAAR_ALLOW_DB_RESET=true
    monkeypatch.delenv("VYAPAAR_ALLOW_DB_RESET", raising=False)
    monkeypatch.setenv("VYAPAAR_ENV", "development")
    with pytest.raises(DatabaseAdminError):
        reset_development_database(db_path, allow_reset=True)

    # Refuses reset in production even with allow_reset=True and VYAPAAR_ALLOW_DB_RESET=true
    monkeypatch.setenv("VYAPAAR_ALLOW_DB_RESET", "true")
    monkeypatch.setenv("VYAPAAR_ENV", "production")
    with pytest.raises(DatabaseAdminError):
        reset_development_database(db_path, allow_reset=True)

    # Allowed in development with explicit flags, and takes backup before reset
    monkeypatch.setenv("VYAPAAR_ENV", "development")
    reset_result = reset_development_database(
        db_path, allow_reset=True, backup_dir=tmp_path / "pre_reset_backups"
    )
    assert reset_result["schema_version"] == CURRENT_SCHEMA_VERSION
    assert len(reset_result["seeded_skus"]) >= 1
    assert Path(str(reset_result["backup"]["backup_path"])).exists()

    # Restore from backup recovers seeded products
    restore_info = restore_database(backup_path, db_path)
    assert restore_info["integrity_check"] == "ok"
    repo = ProductRepository(db_path)
    assert len(repo.list_products()) == len(seeded)


def test_v3_migration_adds_category_default_general_and_rolls_back_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "v2_upgrade.sqlite3"
    repo = ProductRepository(db_path)
    created = repo.create(
        ProductCreateInput(
            name="Basmati Rice",
            sku="RICE-1KG",
            price_paise=12000,
            stock_quantity=15,
            low_stock_threshold=3,
            unit="kg",
            aliases=["chawal"],
        )
    )
    assert created.category == "general"

    # Simulate a v2 database without the category column
    v2_path = tmp_path / "legacy_v2.sqlite3"
    with sqlite3.connect(v2_path) as conn:
        conn.execute(
            """
            CREATE TABLE products (
                product_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                sku TEXT NOT NULL COLLATE NOCASE UNIQUE,
                unit_price REAL NOT NULL CHECK (unit_price >= 0),
                price_paise INTEGER NOT NULL CHECK (price_paise >= 0),
                unit TEXT NOT NULL DEFAULT 'piece',
                aliases_json TEXT NOT NULL DEFAULT '[]',
                stock_quantity INTEGER NOT NULL CHECK (stock_quantity >= 0),
                low_stock_threshold INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO products
                (product_id, name, sku, unit_price, price_paise, unit, aliases_json,
                 stock_quantity, low_stock_threshold, is_active, created_at, updated_at)
            VALUES (42, 'Atta', 'ATTA-5KG', 250.0, 25000, 'kg', '["आटा"]',
                    8, 2, 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute("PRAGMA user_version = 2")
        conn.commit()

    # Rollback test if _migrate_to_v3 fails mid-transaction
    def failing_v3(connection: sqlite3.Connection) -> None:
        connection.execute(
            "ALTER TABLE products ADD COLUMN category TEXT NOT NULL DEFAULT 'general'"
        )
        raise RuntimeError("simulated v3 failure")

    monkeypatch.setattr("apps.mcp_server.system.migrations._migrate_to_v3", failing_v3)
    with pytest.raises(RuntimeError, match="simulated v3 failure"):
        run_migrations(v2_path)

    with sqlite3.connect(v2_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
        assert "category" not in cols

    monkeypatch.undo()
    from apps.mcp_server.system.migrations import CURRENT_SCHEMA_VERSION
    assert run_migrations(v2_path) == CURRENT_SCHEMA_VERSION

    upgraded_repo = ProductRepository(v2_path)
    migrated_item = upgraded_repo.get(42)
    assert migrated_item is not None
    assert migrated_item.name == "Atta"
    assert migrated_item.price_paise == 25000
    assert migrated_item.aliases == ["आटा"]
    assert migrated_item.category == "general"
