import sqlite3

import pytest
from pydantic import ValidationError

from apps.mcp_server.inventory.inventory_repository import (
    DuplicateSKUError,
    ProductRepository,
)
from apps.mcp_server.inventory.inventory_schemas import (
    DeleteProductInput,
    ProductCreateInput,
    ProductUpdateInput,
)


def product(**overrides: object) -> ProductCreateInput:
    values: dict[str, object] = {
        "name": "Tea",
        "sku": "tea-001",
        "unit_price": 5.5,
        "stock_quantity": 12,
        "low_stock_threshold": 3,
    }
    values.update(overrides)
    return ProductCreateInput.model_validate(values)


def test_product_crud_persists_across_repository_instances(tmp_path) -> None:
    database = tmp_path / "inventory.sqlite3"
    repository = ProductRepository(database)

    created = repository.create(product())
    assert created.sku == "TEA-001"
    assert created.is_low_stock is False
    assert repository.get(created.product_id) == created

    updated = repository.update(
        ProductUpdateInput(product_id=created.product_id, stock_quantity=2)
    )
    assert updated is not None
    assert updated.stock_quantity == 2
    assert updated.is_low_stock is True
    assert ProductRepository(database).get(created.product_id) == updated

    assert repository.delete(created.product_id) is True
    assert repository.get(created.product_id) is None
    assert repository.delete(created.product_id) is False


def test_stock_and_threshold_must_be_non_negative_integers() -> None:
    with pytest.raises(ValidationError):
        product(stock_quantity=-1)
    with pytest.raises(ValidationError):
        product(low_stock_threshold=-1)
    with pytest.raises(ValidationError):
        product(stock_quantity=1.5)
    with pytest.raises(ValidationError):
        product(unit_price=True)


def test_unit_price_accepts_cents_and_rejects_excess_decimal_precision(tmp_path) -> None:
    repository = ProductRepository(tmp_path / "inventory.sqlite3")
    created = repository.create(product(unit_price=1.23))
    persisted = repository.get(created.product_id)
    assert persisted is not None
    assert persisted.unit_price == 1.23

    with pytest.raises(ValidationError, match="at most two decimal places"):
        product(unit_price=1.231)
    with pytest.raises(ValidationError, match="at most two decimal places"):
        ProductUpdateInput(product_id=created.product_id, unit_price=1.231)


def test_duplicate_skus_are_rejected_case_insensitively(tmp_path) -> None:
    repository = ProductRepository(tmp_path / "inventory.sqlite3")
    repository.create(product())

    with pytest.raises(DuplicateSKUError, match="TEA-001"):
        repository.create(product(sku="Tea-001"))


def test_low_stock_query_includes_quantity_at_or_below_threshold(tmp_path) -> None:
    repository = ProductRepository(tmp_path / "inventory.sqlite3")
    low = repository.create(product(sku="LOW", stock_quantity=2, low_stock_threshold=2))
    empty = repository.create(product(sku="EMPTY", stock_quantity=0, low_stock_threshold=0))
    repository.create(product(sku="OK", stock_quantity=3, low_stock_threshold=2))

    low_stock = repository.list_products(low_stock_only=True)
    assert {item.product_id for item in low_stock} == {low.product_id, empty.product_id}


def test_update_requires_non_null_product_fields() -> None:
    with pytest.raises(ValidationError):
        ProductUpdateInput(product_id=1)
    with pytest.raises(ValidationError):
        ProductUpdateInput(product_id=1, name=None)


def test_delete_requires_explicit_confirmation() -> None:
    with pytest.raises(ValidationError):
        DeleteProductInput(product_id=1)
    with pytest.raises(ValidationError):
        DeleteProductInput(product_id=1, confirmation="delete")


def test_sqlite_rejects_negative_stock_even_without_pydantic(tmp_path) -> None:
    database = tmp_path / "inventory.sqlite3"
    ProductRepository(database)

    with sqlite3.connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO products
                    (name, sku, unit_price, stock_quantity, low_stock_threshold,
                     created_at, updated_at)
                VALUES ('Invalid', 'INVALID', 1, -1, 0, 'now', 'now')
                """
            )


def test_database_open_failure_is_reported_instead_of_returning_empty_data(tmp_path) -> None:
    database_path = tmp_path / "not-a-database"
    database_path.mkdir()

    with pytest.raises(sqlite3.OperationalError):
        ProductRepository(database_path)


def test_failed_insert_rolls_back_without_creating_a_partial_product(tmp_path) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    repository = ProductRepository(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_test_product
            BEFORE INSERT ON products
            WHEN NEW.sku = 'REJECT'
            BEGIN
                SELECT RAISE(ABORT, 'forced insert failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced insert failure"):
        repository.create(product(sku="REJECT"))

    assert repository.list_products() == []


def test_failed_update_rolls_back_all_changed_fields(tmp_path) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    repository = ProductRepository(database_path)
    existing = repository.create(product(sku="UPDATE"))
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_test_update
            BEFORE UPDATE ON products
            WHEN NEW.stock_quantity = 0
            BEGIN
                SELECT RAISE(ABORT, 'forced update failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced update failure"):
        repository.update(
            ProductUpdateInput(
                product_id=existing.product_id,
                name="Changed name",
                stock_quantity=0,
            )
        )

    assert repository.get(existing.product_id) == existing
