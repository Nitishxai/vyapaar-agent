import hashlib
import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Generator
from uuid import UUID

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import are_units_compatible
from apps.mcp_server.orders.order_schemas import (
    OrderActionOutput,
    OrderDraftResult,
    OrderItemOutput,
    OrderOutput,
    ParsedOrderItem,
    UnresolvedProductOutput,
)

MAX_SAFE_JSON_INTEGER = 2**53 - 1


class OrderNotFoundError(ValueError):
    pass


class OrderStateError(ValueError):
    pass


class IdempotencyConflictError(ValueError):
    pass


class InsufficientStockError(ValueError):
    def __init__(self, product_name: str, requested: int, available: int) -> None:
        super().__init__(
            f"Insufficient stock for {product_name}: requested {requested}, "
            f"available {available}."
        )


class InvalidCataloguePriceError(ValueError):
    pass


@injectable(deps=[ProductRepository])
class OrderRepository:
    def __init__(self, products: ProductRepository) -> None:
        self.database_path = products.database_path
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    status TEXT NOT NULL
                        CHECK (status IN ('draft', 'confirmed', 'paid', 'cancelled')),
                    total_paise INTEGER NOT NULL CHECK (total_paise >= 0),
                    create_idempotency_key TEXT NOT NULL UNIQUE,
                    create_request_hash TEXT NOT NULL,
                    confirmation_idempotency_key TEXT UNIQUE,
                    release_idempotency_key TEXT UNIQUE,
                    payment_idempotency_key TEXT UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS order_items (
                    order_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id INTEGER NOT NULL
                        REFERENCES orders(order_id) ON DELETE RESTRICT,
                    product_id INTEGER NOT NULL,
                    product_name_snapshot TEXT NOT NULL,
                    unit_snapshot TEXT,
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    unit_price_paise INTEGER NOT NULL CHECK (unit_price_paise >= 0),
                    line_total_paise INTEGER NOT NULL
                        CHECK (line_total_paise >= 0)
                        CHECK (line_total_paise = quantity * unit_price_paise)
                );
                CREATE INDEX IF NOT EXISTS order_items_order_id_idx
                    ON order_items(order_id, order_item_id);
                CREATE TABLE IF NOT EXISTS stock_reservations (
                    order_id INTEGER NOT NULL
                        REFERENCES orders(order_id) ON DELETE RESTRICT,
                    product_id INTEGER NOT NULL
                        REFERENCES products(product_id) ON DELETE RESTRICT,
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    PRIMARY KEY (order_id, product_id)
                );
                CREATE INDEX IF NOT EXISTS stock_reservations_product_id_idx
                    ON stock_reservations(product_id);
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

    @contextmanager
    def _write_connection(self) -> Generator[sqlite3.Connection, None, None]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _normalize_product_name(value: str) -> str:
        normalized = unicodedata.normalize("NFKC", value)
        return " ".join(normalized.split()).casefold()

    @staticmethod
    def _spelling_variant_key(value: str) -> str:
        return re.sub(r"([a-z])\1+", r"\1", value)

    @staticmethod
    def _edit_distance_at_most_one(left: str, right: str) -> bool:
        if left == right:
            return True
        if abs(len(left) - len(right)) > 1:
            return False
        if len(left) == len(right):
            diffs = sum(1 for a, b in zip(left, right) if a != b)
            return diffs == 1
        shorter, longer = (left, right) if len(left) < len(right) else (right, left)
        i = j = diffs = 0
        while i < len(shorter) and j < len(longer):
            if shorter[i] == longer[j]:
                i += 1
                j += 1
            else:
                diffs += 1
                if diffs > 1:
                    return False
                j += 1
        return True

    @staticmethod
    def _price_in_paise(value: object) -> int:
        try:
            price = Decimal(str(value))
        except (InvalidOperation, ValueError) as error:
            raise InvalidCataloguePriceError(
                "The catalogue contains an invalid product price."
            ) from error
        paise = price * 100
        if (
            not price.is_finite()
            or price < 0
            or paise != paise.to_integral_value()
            or paise > MAX_SAFE_JSON_INTEGER
        ):
            raise InvalidCataloguePriceError(
                "The catalogue price cannot be represented safely in paise."
            )
        return int(paise)

    @staticmethod
    def _order_output(connection: sqlite3.Connection, order_id: int) -> OrderOutput:
        order = connection.execute(
            "SELECT * FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if order is None:
            raise OrderNotFoundError(f"Order {order_id} was not found.")
        lines = connection.execute(
            """
            SELECT product_id, product_name_snapshot, unit_snapshot, quantity,
                   unit_price_paise, line_total_paise
            FROM order_items
            WHERE order_id = ?
            ORDER BY order_item_id
            """,
            (order_id,),
        ).fetchall()
        line_total_paise = sum(
            line["line_total_paise"] for line in lines
        )
        if not lines or line_total_paise != order["total_paise"]:
            raise sqlite3.DatabaseError(
                "The stored order total does not match its line items."
            )
        return OrderOutput(
            order_id=order["order_id"],
            status=order["status"],
            total_paise=order["total_paise"],
            items=[
                OrderItemOutput(
                    product_id=line["product_id"],
                    product_name=line["product_name_snapshot"],
                    unit=line["unit_snapshot"],
                    quantity=line["quantity"],
                    unit_price_paise=line["unit_price_paise"],
                    line_total_paise=line["line_total_paise"],
                )
                for line in lines
            ],
            created_at=order["created_at"],
            updated_at=order["updated_at"],
        )

    @staticmethod
    def _check_key_owner(
        connection: sqlite3.Connection,
        column: str,
        key: str,
        order_id: int,
    ) -> None:
        if column not in {
            "confirmation_idempotency_key",
            "release_idempotency_key",
            "payment_idempotency_key",
        }:
            raise ValueError("Unsupported idempotency key column")
        owner = connection.execute(
            f"SELECT order_id FROM orders WHERE {column} = ?", (key,)
        ).fetchone()
        if owner is not None and owner["order_id"] != order_id:
            raise IdempotencyConflictError(
                "This idempotency key has already been used for another order."
            )

    def find_created_order(
        self, idempotency_key: UUID, request_hash: str
    ) -> OrderDraftResult | None:
        key = str(idempotency_key)
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT order_id, create_request_hash
                FROM orders
                WHERE create_idempotency_key = ?
                """,
                (key,),
            ).fetchone()
            if row is None:
                return None
            if row["create_request_hash"] != request_hash:
                raise IdempotencyConflictError(
                    "This idempotency key was already used for a different order request."
                )
            return OrderDraftResult(
                status="draft",
                order=self._order_output(connection, row["order_id"]),
                unresolved_items=[],
                message="The existing order draft was returned.",
                replayed=True,
            )

    def create_order_draft(
        self,
        items: list[ParsedOrderItem],
        idempotency_key: UUID,
        request_hash: str,
    ) -> OrderDraftResult:
        key = str(idempotency_key)
        with self._write_connection() as connection:
            existing = connection.execute(
                """
                SELECT order_id, create_request_hash
                FROM orders
                WHERE create_idempotency_key = ?
                """,
                (key,),
            ).fetchone()
            if existing is not None:
                if existing["create_request_hash"] != request_hash:
                    raise IdempotencyConflictError(
                        "This idempotency key was already used for a different order request."
                    )
                return OrderDraftResult(
                    status="draft",
                    order=self._order_output(connection, existing["order_id"]),
                    unresolved_items=[],
                    message="The existing order draft was returned.",
                    replayed=True,
                )

            products = connection.execute(
                """
                SELECT product_id, name, unit_price, price_paise, unit, aliases_json, is_active
                FROM products
                ORDER BY product_id
                """
            ).fetchall()
            normalized_catalogue: list[tuple[sqlite3.Row, set[str]]] = []
            for row in products:
                names = {self._normalize_product_name(row["name"])}
                raw_aliases = row["aliases_json"] if "aliases_json" in row.keys() else "[]"
                try:
                    parsed_aliases = json.loads(raw_aliases or "[]")
                    if isinstance(parsed_aliases, list):
                        for alias in parsed_aliases:
                            if isinstance(alias, str) and alias.strip():
                                names.add(self._normalize_product_name(alias))
                except (TypeError, ValueError):
                    pass
                normalized_catalogue.append((row, names))

            matched: list[tuple[ParsedOrderItem, sqlite3.Row, int, int]] = []
            unresolved: list[UnresolvedProductOutput] = []
            total_paise = 0

            for item in items:
                requested_name = self._normalize_product_name(item.product_name)
                matches = [
                    row
                    for row, names in normalized_catalogue
                    if requested_name in names
                ]
                if not matches and len(requested_name) >= 4 and requested_name.isascii():
                    req_key = self._spelling_variant_key(requested_name)
                    matches = [
                        row
                        for row, names in normalized_catalogue
                        if any(
                            len(name) >= 4 and name.isascii()
                            and (
                                self._spelling_variant_key(name) == req_key
                                or self._edit_distance_at_most_one(requested_name, name)
                            )
                            for name in names
                        )
                    ]
                if not matches:
                    unresolved.append(
                        UnresolvedProductOutput(
                            product_name=item.product_name,
                            reason="unknown",
                        )
                    )
                    continue
                active_matches = [
                    row for row in matches if int(row["is_active"]) == 1
                ]
                if not active_matches:
                    unresolved.append(
                        UnresolvedProductOutput(
                            product_name=item.product_name,
                            reason="inactive",
                        )
                    )
                    continue
                if len(active_matches) > 1:
                    unresolved.append(
                        UnresolvedProductOutput(
                            product_name=item.product_name,
                            reason="ambiguous",
                        )
                    )
                    continue

                product = active_matches[0]
                product_unit = str(product["unit"] or "piece")
                if (
                    item.unit is not None
                    and not are_units_compatible(item.unit, product_unit)
                ):
                    unresolved.append(
                        UnresolvedProductOutput(
                            product_name=item.product_name,
                            reason="incompatible_unit",
                        )
                    )
                    continue
                unit_price_paise = (
                    int(product["price_paise"])
                    if product["price_paise"] is not None
                    else self._price_in_paise(product["unit_price"])
                )
                if unit_price_paise < 0 or unit_price_paise > MAX_SAFE_JSON_INTEGER:
                    raise ValueError("Product price cannot be represented safely in paise.")
                if item.quantity > MAX_SAFE_JSON_INTEGER:
                    raise ValueError("Order quantity exceeds the supported limit.")
                line_total_paise = unit_price_paise * item.quantity
                if line_total_paise > MAX_SAFE_JSON_INTEGER:
                    raise ValueError("Order line total exceeds the supported limit.")
                total_paise += line_total_paise
                if total_paise > MAX_SAFE_JSON_INTEGER:
                    raise ValueError("Order total exceeds the supported limit.")
                matched.append(
                    (item, product, unit_price_paise, line_total_paise)
                )

            if unresolved:
                return OrderDraftResult(
                    status="needs_clarification",
                    order=None,
                    unresolved_items=unresolved,
                    message=(
                        "Some requested products could not be matched uniquely "
                        "to the catalogue. Clarify the product names and retry."
                    ),
                )

            now = self._now()
            cursor = connection.execute(
                """
                INSERT INTO orders
                    (status, total_paise, create_idempotency_key,
                     create_request_hash, created_at, updated_at)
                VALUES ('draft', ?, ?, ?, ?, ?)
                """,
                (total_paise, key, request_hash, now, now),
            )
            order_id = cursor.lastrowid
            for item, product, unit_price_paise, line_total_paise in matched:
                connection.execute(
                    """
                    INSERT INTO order_items
                        (order_id, product_id, product_name_snapshot, unit_snapshot,
                         quantity, unit_price_paise, line_total_paise)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_id,
                        product["product_id"],
                        product["name"],
                        item.unit,
                        item.quantity,
                        unit_price_paise,
                        line_total_paise,
                    ),
                )
            return OrderDraftResult(
                status="draft",
                order=self._order_output(connection, order_id),
                unresolved_items=[],
                message="Order draft created. Review the catalogue-priced items before confirming.",
            )

    def get_order(self, order_id: int) -> OrderOutput:
        with self._connection() as connection:
            return self._order_output(connection, order_id)

    def count_orders(self) -> int:
        with self._connection() as connection:
            row = connection.execute("SELECT COUNT(*) FROM orders").fetchone()
        return int(row[0])

    def available_stock(self, product_id: int) -> int:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT stock_quantity FROM products WHERE product_id = ?",
                (product_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Product {product_id} was not found.")
            reserved = connection.execute(
                """
                SELECT COALESCE(SUM(quantity), 0)
                FROM stock_reservations
                WHERE product_id = ?
                """,
                (product_id,),
            ).fetchone()[0]
        return int(row["stock_quantity"] - reserved)

    def reservations_for_order(self, order_id: int) -> list[tuple[int, int]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT product_id, quantity
                FROM stock_reservations
                WHERE order_id = ?
                ORDER BY product_id
                """,
                (order_id,),
            ).fetchall()
        return [(row["product_id"], row["quantity"]) for row in rows]

    def confirm_order(
        self, order_id: int, idempotency_key: UUID
    ) -> OrderActionOutput:
        key = str(idempotency_key)
        with self._write_connection() as connection:
            order = connection.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if order is None:
                raise OrderNotFoundError(f"Order {order_id} was not found.")
            self._check_key_owner(
                connection, "confirmation_idempotency_key", key, order_id
            )
            if order["confirmation_idempotency_key"] == key:
                return OrderActionOutput(
                    order=self._order_output(connection, order_id), replayed=True
                )
            if order["status"] != "draft":
                raise OrderStateError(
                    f"Order {order_id} cannot be confirmed from state {order['status']}."
                )

            lines = connection.execute(
                """
                SELECT product_id, product_name_snapshot, SUM(quantity) AS quantity
                FROM order_items
                WHERE order_id = ?
                GROUP BY product_id, product_name_snapshot
                ORDER BY product_id
                """,
                (order_id,),
            ).fetchall()
            reservations: list[tuple[int, int]] = []
            for line in lines:
                product = connection.execute(
                    "SELECT stock_quantity, is_active FROM products WHERE product_id = ?",
                    (line["product_id"],),
                ).fetchone()
                if product is None or int(product["is_active"]) != 1:
                    raise OrderStateError(
                        f"Catalogue product {line['product_name_snapshot']} is no longer available."
                    )
                reserved = connection.execute(
                    """
                    SELECT COALESCE(SUM(quantity), 0)
                    FROM stock_reservations
                    WHERE product_id = ?
                    """,
                    (line["product_id"],),
                ).fetchone()[0]
                available = int(product["stock_quantity"] - reserved)
                quantity = int(line["quantity"])
                if quantity > available:
                    raise InsufficientStockError(
                        line["product_name_snapshot"], quantity, available
                    )
                reservations.append((line["product_id"], quantity))

            for product_id, quantity in reservations:
                connection.execute(
                    """
                    INSERT INTO stock_reservations (order_id, product_id, quantity)
                    VALUES (?, ?, ?)
                    """,
                    (order_id, product_id, quantity),
                )
            now = self._now()
            cursor = connection.execute(
                """
                UPDATE orders
                SET status = 'confirmed', confirmation_idempotency_key = ?,
                    updated_at = ?
                WHERE order_id = ? AND status = 'draft'
                """,
                (key, now, order_id),
            )
            if cursor.rowcount != 1:
                raise OrderStateError(
                    f"Order {order_id} could not be confirmed from its current state."
                )
            return OrderActionOutput(
                order=self._order_output(connection, order_id), replayed=False
            )

    def release_order_reservation(
        self, order_id: int, idempotency_key: UUID
    ) -> OrderActionOutput:
        key = str(idempotency_key)
        with self._write_connection() as connection:
            order = connection.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if order is None:
                raise OrderNotFoundError(f"Order {order_id} was not found.")
            self._check_key_owner(connection, "release_idempotency_key", key, order_id)
            if order["release_idempotency_key"] == key:
                return OrderActionOutput(
                    order=self._order_output(connection, order_id), replayed=True
                )
            if order["status"] != "confirmed":
                raise OrderStateError(
                    f"Order {order_id} cannot release stock from state {order['status']}."
                )
            payments_table = connection.execute(
                """
                SELECT 1 FROM sqlite_master
                WHERE type = 'table' AND name = 'simulated_payments'
                """
            ).fetchone()
            if payments_table is not None:
                active_payment = connection.execute(
                    """
                    SELECT 1 FROM simulated_payments
                    WHERE order_id = ?
                        AND status IN ('PENDING', 'PAID_SIMULATED')
                    LIMIT 1
                    """,
                    (order_id,),
                ).fetchone()
                if active_payment is not None:
                    raise OrderStateError(
                        "A pending or simulated-success payment prevents reservation release."
                    )
            expected = connection.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT product_id
                    FROM order_items
                    WHERE order_id = ?
                    GROUP BY product_id
                )
                """,
                (order_id,),
            ).fetchone()[0]
            cursor = connection.execute(
                "DELETE FROM stock_reservations WHERE order_id = ?", (order_id,)
            )
            if cursor.rowcount != expected:
                raise OrderStateError(
                    "The order reservation is incomplete; no reservation was released."
                )
            status_cursor = connection.execute(
                """
                UPDATE orders
                SET status = 'cancelled', release_idempotency_key = ?,
                    updated_at = ?
                WHERE order_id = ? AND status = 'confirmed'
                """,
                (key, self._now(), order_id),
            )
            if status_cursor.rowcount != 1:
                raise OrderStateError(
                    f"Order {order_id} could not be cancelled from its current state."
                )
            return OrderActionOutput(
                order=self._order_output(connection, order_id), replayed=False
            )

def order_request_hash(order_text: str) -> str:
    return hashlib.sha256(order_text.encode("utf-8")).hexdigest()
