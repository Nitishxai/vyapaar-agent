import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_schemas import (
    ProductCreateInput,
    ProductOutput,
    ProductUpdateInput,
)


class DuplicateSKUError(ValueError):
    pass


class ProductHasActiveReservationsError(ValueError):
    pass


@injectable()
class ProductRepository:
    def __init__(self, database_path: str | Path | None = None) -> None:
        configured_path = database_path or os.environ.get("VYAPAAR_INVENTORY_DB_PATH")
        if not configured_path:
            project_root = Path(__file__).resolve().parents[3]
            configured_path = project_root / "data" / "inventory.sqlite3"
        self.database_path = Path(configured_path).expanduser().resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS products (
                    product_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    sku TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    unit_price REAL NOT NULL CHECK (unit_price >= 0),
                    stock_quantity INTEGER NOT NULL CHECK (stock_quantity >= 0),
                    low_stock_threshold INTEGER NOT NULL DEFAULT 0
                        CHECK (low_stock_threshold >= 0),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        connection = sqlite3.connect(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _active_reserved_quantity(
        connection: sqlite3.Connection, product_id: int
    ) -> int:
        reservation_table = connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'stock_reservations'
            """
        ).fetchone()
        if reservation_table is None:
            return 0
        row = connection.execute(
            """
            SELECT COALESCE(SUM(quantity), 0)
            FROM stock_reservations
            WHERE product_id = ?
            """,
            (product_id,),
        ).fetchone()
        return int(row[0])

    @staticmethod
    def _product(row: sqlite3.Row) -> ProductOutput:
        return ProductOutput.model_validate(dict(row))

    @staticmethod
    def _now() -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    def create(self, product: ProductCreateInput) -> ProductOutput:
        now = self._now()
        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO products
                        (name, sku, unit_price, stock_quantity, low_stock_threshold,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        product.name,
                        product.sku,
                        product.unit_price,
                        product.stock_quantity,
                        product.low_stock_threshold,
                        now,
                        now,
                    ),
                )
                row = connection.execute(
                    """
                    SELECT *, stock_quantity <= low_stock_threshold AS is_low_stock
                    FROM products WHERE product_id = ?
                    """,
                    (cursor.lastrowid,),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            if "products.sku" in str(exc):
                raise DuplicateSKUError(f"SKU '{product.sku}' already exists") from exc
            raise
        if row is None:
            raise RuntimeError("Product was inserted but could not be retrieved")
        return self._product(row)

    def get(self, product_id: int) -> ProductOutput | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT *, stock_quantity <= low_stock_threshold AS is_low_stock
                FROM products WHERE product_id = ?
                """,
                (product_id,),
            ).fetchone()
        return self._product(row) if row is not None else None

    def list_products(self, *, low_stock_only: bool = False) -> list[ProductOutput]:
        query = """
            SELECT *, stock_quantity <= low_stock_threshold AS is_low_stock
            FROM products
        """
        if low_stock_only:
            query += " WHERE stock_quantity <= low_stock_threshold"
        query += " ORDER BY name COLLATE NOCASE, product_id"
        with self._connection() as connection:
            rows = connection.execute(query).fetchall()
        return [self._product(row) for row in rows]

    def update(self, product: ProductUpdateInput) -> ProductOutput | None:
        fields = product.model_dump(exclude={"product_id"}, exclude_unset=True)
        if "sku" in fields and fields["sku"] is not None:
            fields["sku"] = fields["sku"].upper()
        assignments = ", ".join(f"{field} = ?" for field in fields)
        values = [*fields.values(), self._now(), product.product_id]
        try:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                if "stock_quantity" in fields:
                    reserved = self._active_reserved_quantity(
                        connection, product.product_id
                    )
                    if fields["stock_quantity"] < reserved:
                        raise ProductHasActiveReservationsError(
                            "Stock cannot be reduced below the quantity reserved "
                            "for confirmed orders."
                        )
                cursor = connection.execute(
                    f"UPDATE products SET {assignments}, updated_at = ? WHERE product_id = ?",
                    values,
                )
                if cursor.rowcount == 0:
                    return None
                row = connection.execute(
                    """
                    SELECT *, stock_quantity <= low_stock_threshold AS is_low_stock
                    FROM products WHERE product_id = ?
                    """,
                    (product.product_id,),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            if "products.sku" in str(exc):
                raise DuplicateSKUError(f"SKU '{fields['sku']}' already exists") from exc
            raise
        if row is None:
            raise RuntimeError("Updated product could not be retrieved")
        return self._product(row)

    def delete(self, product_id: int) -> bool:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reserved = self._active_reserved_quantity(connection, product_id)
            if reserved:
                raise ProductHasActiveReservationsError(
                    "A product with an active order reservation cannot be deleted."
                )
            cursor = connection.execute(
                "DELETE FROM products WHERE product_id = ?", (product_id,)
            )
        return cursor.rowcount > 0
