import json
import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_schemas import (
    CheckStockInput,
    CheckStockOutput,
    ProductCreateInput,
    ProductOutput,
    ProductUpdateInput,
    are_units_compatible,
    normalize_unit,
)
from apps.mcp_server.system.migrations import (
    paise_to_rupees_float,
    price_to_paise,
    run_migrations,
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
        run_migrations(self.database_path)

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
        data = dict(row)
        if data.get("price_paise") is None:
            data["price_paise"] = price_to_paise(data["unit_price"])
        data["unit_price"] = paise_to_rupees_float(int(data["price_paise"]))
        raw_aliases = data.pop("aliases_json", "[]")
        if isinstance(raw_aliases, str):
            try:
                parsed_aliases = json.loads(raw_aliases)
                data["aliases"] = [str(item) for item in parsed_aliases] if isinstance(parsed_aliases, list) else []
            except json.JSONDecodeError:
                data["aliases"] = []
        data["is_active"] = bool(data.get("is_active", 1))
        if not data.get("unit"):
            data["unit"] = "piece"
        if not data.get("category"):
            data["category"] = "general"
        return ProductOutput.model_validate(data)

    @staticmethod
    def _now() -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    def create(self, product: ProductCreateInput) -> ProductOutput:
        now = self._now()
        price_paise = (
            product.price_paise
            if product.price_paise is not None
            else price_to_paise(product.unit_price)
        )
        unit_price = paise_to_rupees_float(price_paise)
        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO products
                        (name, sku, unit_price, price_paise, unit, category, aliases_json,
                         stock_quantity, low_stock_threshold, is_active,
                         created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        product.name,
                        product.sku,
                        unit_price,
                        price_paise,
                        product.unit,
                        product.category,
                        json.dumps(product.aliases, ensure_ascii=False),
                        product.stock_quantity,
                        product.low_stock_threshold,
                        1 if product.is_active else 0,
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

    def list_products(
        self,
        *,
        low_stock_only: bool = False,
        include_inactive: bool = True,
        category: str | None = None,
    ) -> list[ProductOutput]:
        query = """
            SELECT *, stock_quantity <= low_stock_threshold AS is_low_stock
            FROM products
        """
        clauses: list[str] = []
        params: list[object] = []
        if low_stock_only:
            clauses.append("stock_quantity <= low_stock_threshold")
            clauses.append("is_active = 1")
        elif not include_inactive:
            clauses.append("is_active = 1")
        if category is not None:
            clauses.append("LOWER(category) = LOWER(?)")
            params.append(category)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY name COLLATE NOCASE, product_id"
        with self._connection() as connection:
            rows = connection.execute(query, tuple(params)).fetchall()
        return [self._product(row) for row in rows]

    @staticmethod
    def _norm(value: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", value).strip().casefold().split())

    def search_products(
        self, query: str, *, include_inactive: bool = False
    ) -> list[ProductOutput]:
        needle = self._norm(query)
        if not needle:
            return []
        candidates = self.list_products(include_inactive=include_inactive)
        ranked: list[tuple[int, ProductOutput]] = []
        for product in candidates:
            sku_norm = self._norm(product.sku)
            name_norm = self._norm(product.name)
            alias_norms = [self._norm(alias) for alias in product.aliases]
            if sku_norm == needle:
                ranked.append((0, product))
            elif name_norm == needle or needle in alias_norms:
                ranked.append((1, product))
            elif (
                needle in sku_norm
                or needle in name_norm
                or needle in self._norm(product.category)
                or any(needle in a for a in alias_norms)
            ):
                ranked.append((2, product))
        ranked.sort(key=lambda item: (item[0], item[1].name.casefold(), item[1].product_id))
        return [item[1] for item in ranked]

    def check_stock(self, payload: CheckStockInput) -> CheckStockOutput:
        product: ProductOutput | None = None
        if payload.product_id is not None:
            product = self.get(payload.product_id)
        elif payload.sku is not None:
            sku_norm = self._norm(payload.sku)
            for candidate in self.list_products(include_inactive=True):
                if self._norm(candidate.sku) == sku_norm:
                    product = candidate
                    break
        elif payload.query is not None:
            matches = self.search_products(payload.query, include_inactive=True)
            if len(matches) > 1:
                exact = [
                    m for m in matches
                    if self._norm(m.name) == self._norm(payload.query)
                    or self._norm(m.sku) == self._norm(payload.query)
                    or self._norm(payload.query) in [self._norm(a) for a in m.aliases]
                ]
                if len(exact) == 1:
                    product = exact[0]
                else:
                    raise ValueError(
                        f"Multiple products match '{payload.query}'. Specify product_id or SKU."
                    )
            elif matches:
                product = matches[0]

        if product is None:
            raise ValueError("Matching product not found")

        with self._connection() as connection:
            reserved = self._active_reserved_quantity(connection, product.product_id)
        available = max(0, product.stock_quantity - reserved)

        unit_compatible = True
        if payload.requested_unit is not None:
            unit_compatible = are_units_compatible(payload.requested_unit, product.unit)

        needed = payload.requested_quantity if payload.requested_quantity is not None else 1
        sufficient = product.is_active and unit_compatible and available >= needed

        if not product.is_active:
            message = f"{product.name} ({product.sku}) is inactive and unavailable for new orders."
        elif not unit_compatible:
            try:
                req_norm = normalize_unit(payload.requested_unit)
            except ValueError:
                req_norm = str(payload.requested_unit)
            message = (
                f"Unit mismatch for {product.name}: inventory is tracked in '{product.unit}', "
                f"cannot fulfill '{req_norm}' without explicit conversion."
            )
        elif available < needed:
            message = (
                f"Insufficient stock for {product.name}: {available} {product.unit} available, "
                f"{needed} requested."
            )
        elif product.is_low_stock:
            message = (
                f"Low stock alert for {product.name}: {available} {product.unit} available "
                f"(threshold {product.low_stock_threshold})."
            )
        else:
            message = f"{product.name}: {available} {product.unit} available."

        return CheckStockOutput(
            product_id=product.product_id,
            name=product.name,
            sku=product.sku,
            unit=product.unit,
            stock_quantity=product.stock_quantity,
            reserved_quantity=reserved,
            available_quantity=available,
            low_stock_threshold=product.low_stock_threshold,
            is_low_stock=product.is_low_stock,
            is_active=product.is_active,
            unit_compatible=unit_compatible,
            sufficient_stock=sufficient,
            message=message,
        )

    def update(self, product: ProductUpdateInput) -> ProductOutput | None:
        fields = product.model_dump(exclude={"product_id"}, exclude_unset=True)
        if "sku" in fields and fields["sku"] is not None:
            fields["sku"] = fields["sku"].upper()
        if "price_paise" in fields or "unit_price" in fields:
            if fields.get("price_paise") is not None:
                resolved_paise = int(fields["price_paise"])
            else:
                resolved_paise = price_to_paise(fields["unit_price"])
            fields["price_paise"] = resolved_paise
            fields["unit_price"] = paise_to_rupees_float(resolved_paise)
        if "aliases" in fields:
            aliases_val = fields.pop("aliases")
            fields["aliases_json"] = json.dumps(aliases_val, ensure_ascii=False)
        if "is_active" in fields:
            fields["is_active"] = 1 if fields["is_active"] else 0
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

    @staticmethod
    def _has_order_or_movement_references(
        connection: sqlite3.Connection, product_id: int
    ) -> bool:
        for table_name in ("order_items", "stock_movements"):
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if exists is not None:
                row = connection.execute(
                    f"SELECT 1 FROM {table_name} WHERE product_id = ? LIMIT 1",
                    (product_id,),
                ).fetchone()
                if row is not None:
                    return True
        return False

    def delete_or_deactivate(self, product_id: int) -> tuple[bool, bool]:
        now = self._now()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reserved = self._active_reserved_quantity(connection, product_id)
            if reserved:
                raise ProductHasActiveReservationsError(
                    "A product with an active order reservation cannot be deleted."
                )
            if self._has_order_or_movement_references(connection, product_id):
                cursor = connection.execute(
                    "UPDATE products SET is_active = 0, updated_at = ? WHERE product_id = ?",
                    (now, product_id),
                )
                return cursor.rowcount > 0, True
            cursor = connection.execute(
                "DELETE FROM products WHERE product_id = ?", (product_id,)
            )
            return cursor.rowcount > 0, False

    def delete(self, product_id: int) -> bool:
        found, _ = self.delete_or_deactivate(product_id)
        return found
