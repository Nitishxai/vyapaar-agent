import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import (
    ConfirmStockDeductionOutput,
    StockMovementOutput,
)


class FinalizationRepositoryError(ValueError):
    code = "STOCK_FINALIZATION_ERROR"


class FinalizationOrderNotFoundError(FinalizationRepositoryError):
    code = "ORDER_NOT_FOUND"


class FinalizationPaymentNotFoundError(FinalizationRepositoryError):
    code = "PAYMENT_NOT_FOUND"


class FinalizationPaymentOrderMismatchError(FinalizationRepositoryError):
    code = "PAYMENT_ORDER_MISMATCH"


class PaymentExpiredError(FinalizationRepositoryError):
    code = "PAYMENT_EXPIRED"


class PaymentNotPaidError(FinalizationRepositoryError):
    code = "PAYMENT_NOT_PAID"


class OrderAlreadyFinalizedError(FinalizationRepositoryError):
    code = "ORDER_ALREADY_FINALIZED"


class FinalizationOrderStateError(FinalizationRepositoryError):
    code = "ORDER_STATE_INVALID"


class DuplicateStockDeductionError(FinalizationRepositoryError):
    code = "DUPLICATE_STOCK_DEDUCTION"


class ReservationMissingError(FinalizationRepositoryError):
    code = "RESERVATION_MISSING"


class ReservationInvalidError(FinalizationRepositoryError):
    code = "RESERVATION_INVALID"


class FinalizationProductNotFoundError(FinalizationRepositoryError):
    code = "PRODUCT_NOT_FOUND"


class InsufficientPhysicalStockError(FinalizationRepositoryError):
    code = "INSUFFICIENT_STOCK"


@injectable(deps=[ProductRepository])
class StockFinalizationRepository:
    def __init__(self, products: ProductRepository) -> None:
        self.database_path = products.database_path
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS stock_movements (
                    movement_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id INTEGER NOT NULL
                        REFERENCES orders(order_id) ON DELETE RESTRICT,
                    payment_id INTEGER NOT NULL
                        REFERENCES simulated_payments(id) ON DELETE RESTRICT,
                    product_id INTEGER NOT NULL
                        REFERENCES products(product_id) ON DELETE RESTRICT,
                    quantity_delta INTEGER NOT NULL CHECK (quantity_delta < 0),
                    movement_type TEXT NOT NULL CHECK (movement_type IN ('ORDER_FINALIZED')),
                    created_at TEXT NOT NULL,
                    UNIQUE (order_id, product_id, movement_type)
                );
                CREATE INDEX IF NOT EXISTS stock_movements_order_id_idx
                    ON stock_movements(order_id, movement_id);
                CREATE INDEX IF NOT EXISTS stock_movements_payment_id_idx
                    ON stock_movements(payment_id);
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT,
                    before_json TEXT,
                    after_json TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_logs_payment_entity_idx
                    ON audit_logs(entity_type, entity_id, id);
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
    def _json(value: dict[str, object] | None) -> str | None:
        if value is None:
            return None
        return json.dumps(value, separators=(",", ":"), sort_keys=True)

    @staticmethod
    def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
        row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    @classmethod
    def _audit(
        cls,
        connection: sqlite3.Connection,
        *,
        actor_type: str,
        actor_id: str,
        action: str,
        order_id: int | None,
        payment_id: int | None,
        request_id: str,
        result: str,
        before: dict[str, object] | None = None,
        after_extra: dict[str, object] | None = None,
        now: str | None = None,
    ) -> None:
        after_payload: dict[str, object] = {
            "order_id": order_id,
            "payment_id": payment_id,
            "result": result,
        }
        if after_extra:
            after_payload.update(after_extra)
        connection.execute(
            """
            INSERT INTO audit_logs
                (actor_type, actor_id, action, entity_type, entity_id,
                 before_json, after_json, request_id, created_at)
            VALUES (?, ?, ?, 'order', ?, ?, ?, ?, ?)
            """,
            (
                actor_type,
                actor_id,
                action,
                str(order_id) if order_id is not None else None,
                cls._json(before),
                cls._json(after_payload),
                request_id,
                now or cls._now(),
            ),
        )

    def confirm_stock_deduction(
        self,
        *,
        order_id: int,
        payment_id: int,
        actor_type: str,
        actor_id: str,
        request_id: str,
        now: str | None = None,
    ) -> ConfirmStockDeductionOutput:
        current_time = now or self._now()
        with self._write_connection() as connection:
            if not self._table_exists(connection, "orders"):
                raise FinalizationOrderNotFoundError(f"Order {order_id} was not found.")
            if not self._table_exists(connection, "simulated_payments"):
                raise FinalizationPaymentNotFoundError(
                    f"Payment {payment_id} was not found."
                )

            order = connection.execute(
                "SELECT order_id, status FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if order is None:
                raise FinalizationOrderNotFoundError(f"Order {order_id} was not found.")

            payment = connection.execute(
                "SELECT id, order_id, status, expires_at FROM simulated_payments WHERE id = ?",
                (payment_id,),
            ).fetchone()
            if payment is None:
                raise FinalizationPaymentNotFoundError(
                    f"Payment {payment_id} was not found."
                )

            if int(payment["order_id"]) != order_id:
                raise FinalizationPaymentOrderMismatchError(
                    "The payment does not belong to the supplied order."
                )

            payment_status = str(payment["status"])
            if payment_status == "EXPIRED" or (
                payment_status == "PENDING"
                and datetime.fromisoformat(str(payment["expires_at"]))
                <= datetime.fromisoformat(current_time)
            ):
                raise PaymentExpiredError(
                    f"Payment {payment_id} has expired and cannot finalize stock."
                )
            if payment_status != "PAID_SIMULATED":
                raise PaymentNotPaidError(
                    f"Payment {payment_id} has status {payment_status}; expected PAID_SIMULATED."
                )

            order_status = str(order["status"])
            if order_status == "paid":
                raise OrderAlreadyFinalizedError(
                    f"Order {order_id} has already been finalized."
                )
            if order_status != "confirmed":
                raise FinalizationOrderStateError(
                    f"Order {order_id} cannot finalize stock from state {order_status}."
                )

            existing_movement = connection.execute(
                """
                SELECT 1 FROM stock_movements
                WHERE order_id = ? AND movement_type = 'ORDER_FINALIZED'
                LIMIT 1
                """,
                (order_id,),
            ).fetchone()
            if existing_movement is not None:
                raise DuplicateStockDeductionError(
                    f"Stock has already been deducted for order {order_id}."
                )

            if not self._table_exists(connection, "stock_reservations"):
                raise ReservationMissingError(
                    f"Order {order_id} has no active stock reservation."
                )

            expected_rows = connection.execute(
                """
                SELECT product_id, SUM(quantity) AS quantity
                FROM order_items
                WHERE order_id = ?
                GROUP BY product_id
                ORDER BY product_id
                """,
                (order_id,),
            ).fetchall()
            if not expected_rows:
                raise FinalizationOrderStateError(
                    f"Order {order_id} has no line items."
                )

            expected = {
                int(row["product_id"]): int(row["quantity"]) for row in expected_rows
            }
            actual_rows = connection.execute(
                """
                SELECT product_id, quantity
                FROM stock_reservations
                WHERE order_id = ?
                ORDER BY product_id
                """,
                (order_id,),
            ).fetchall()
            if not actual_rows:
                raise ReservationMissingError(
                    f"Order {order_id} has no active stock reservation."
                )
            actual = {int(row["product_id"]): int(row["quantity"]) for row in actual_rows}
            if expected != actual:
                raise ReservationInvalidError(
                    f"Order {order_id} stock reservation does not match its line items."
                )

            movements: list[StockMovementOutput] = []
            before_stock: dict[str, int] = {}
            after_stock: dict[str, int] = {}

            for product_id, quantity in sorted(expected.items()):
                product = connection.execute(
                    "SELECT product_id, name, stock_quantity FROM products WHERE product_id = ?",
                    (product_id,),
                ).fetchone()
                if product is None:
                    raise FinalizationProductNotFoundError(
                        f"Product {product_id} was not found."
                    )
                current_stock = int(product["stock_quantity"])
                if current_stock < quantity:
                    raise InsufficientPhysicalStockError(
                        f"Insufficient physical stock for {product['name']}: "
                        f"requested {quantity}, available {current_stock}."
                    )

                update_cursor = connection.execute(
                    """
                    UPDATE products
                    SET stock_quantity = stock_quantity - ?, updated_at = ?
                    WHERE product_id = ? AND stock_quantity >= ?
                    """,
                    (quantity, current_time, product_id, quantity),
                )
                if update_cursor.rowcount != 1:
                    raise InsufficientPhysicalStockError(
                        f"Insufficient physical stock for product {product_id}."
                    )

                movement_cursor = connection.execute(
                    """
                    INSERT INTO stock_movements
                        (order_id, payment_id, product_id, quantity_delta, movement_type, created_at)
                    VALUES (?, ?, ?, ?, 'ORDER_FINALIZED', ?)
                    """,
                    (order_id, payment_id, product_id, -quantity, current_time),
                )
                remaining = current_stock - quantity
                before_stock[str(product_id)] = current_stock
                after_stock[str(product_id)] = remaining
                movements.append(
                    StockMovementOutput(
                        movement_id=int(movement_cursor.lastrowid),
                        product_id=product_id,
                        quantity_deducted=quantity,
                        remaining_stock=remaining,
                    )
                )

            delete_cursor = connection.execute(
                "DELETE FROM stock_reservations WHERE order_id = ?",
                (order_id,),
            )
            if delete_cursor.rowcount != len(expected):
                raise ReservationInvalidError(
                    f"Order {order_id} reservation count mismatch during consumption."
                )

            order_cursor = connection.execute(
                """
                UPDATE orders
                SET status = 'paid', updated_at = ?
                WHERE order_id = ? AND status = 'confirmed'
                """,
                (current_time, order_id),
            )
            if order_cursor.rowcount != 1:
                raise FinalizationOrderStateError(
                    f"Order {order_id} could not transition to paid."
                )

            self._audit(
                connection,
                actor_type=actor_type,
                actor_id=actor_id,
                action="stock.finalized",
                order_id=order_id,
                payment_id=payment_id,
                request_id=request_id,
                result="FINALIZED",
                before={
                    "order_status": "confirmed",
                    "payment_status": "PAID_SIMULATED",
                    "stock": before_stock,
                },
                after_extra={
                    "order_status": "paid",
                    "payment_status": "PAID_SIMULATED",
                    "stock": after_stock,
                },
                now=current_time,
            )

        return ConfirmStockDeductionOutput(
            order_id=order_id,
            payment_id=payment_id,
            order_status="paid",
            payment_status="PAID_SIMULATED",
            movements=movements,
            finalized_at=current_time,
        )

    def record_rejected_action(
        self,
        *,
        action: str,
        result: str,
        order_id: int | None,
        payment_id: int | None,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> None:
        with self._write_connection() as connection:
            self._audit(
                connection,
                actor_type=actor_type,
                actor_id=actor_id,
                action="stock.finalization_rejected",
                order_id=order_id,
                payment_id=payment_id,
                request_id=request_id,
                result=f"{action}:{result}",
            )
