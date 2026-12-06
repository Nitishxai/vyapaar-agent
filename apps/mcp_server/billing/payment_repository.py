import hashlib
import hmac
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator, Literal
from uuid import UUID

from nitrostack import injectable

from apps.mcp_server.orders.order_repository import (
    MAX_SAFE_JSON_INTEGER,
    OrderRepository,
)

PaymentAction = Literal["success", "failure"]


class PaymentRepositoryError(ValueError):
    code = "PAYMENT_ERROR"


class PaymentOrderNotFoundError(PaymentRepositoryError):
    code = "ORDER_NOT_FOUND"


class PaymentOrderStateError(PaymentRepositoryError):
    code = "ORDER_STATE_INVALID"


class ActivePaymentExistsError(PaymentRepositoryError):
    code = "ACTIVE_PAYMENT_EXISTS"


class PaymentNotFoundError(PaymentRepositoryError):
    code = "PAYMENT_NOT_FOUND"


class PaymentOrderMismatchError(PaymentRepositoryError):
    code = "PAYMENT_ORDER_MISMATCH"


class InvalidSimulationTokenError(PaymentRepositoryError):
    code = "INVALID_SIMULATION_TOKEN"


class PaymentAlreadyFinalizedError(PaymentRepositoryError):
    code = "PAYMENT_ALREADY_FINALIZED"


class PaymentIdempotencyConflictError(PaymentRepositoryError):
    code = "IDEMPOTENCY_CONFLICT"


@injectable(deps=[OrderRepository])
class PaymentRepository:
    def __init__(self, orders: OrderRepository) -> None:
        self.database_path = orders.database_path
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS simulated_payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id INTEGER NOT NULL
                        REFERENCES orders(order_id) ON DELETE RESTRICT,
                    amount_paise INTEGER NOT NULL
                        CHECK (amount_paise >= 0 AND amount_paise <= 9007199254740991),
                    status TEXT NOT NULL
                        CHECK (status IN (
                            'PENDING', 'PAID_SIMULATED', 'PAYMENT_FAILED', 'EXPIRED'
                        )),
                    simulated_reference TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    decided_at TEXT,
                    CHECK (
                        (status = 'PENDING' AND decided_at IS NULL)
                        OR (status != 'PENDING' AND decided_at IS NOT NULL)
                    )
                );
                CREATE TABLE IF NOT EXISTS simulated_payment_action_tokens (
                    payment_id INTEGER NOT NULL
                        REFERENCES simulated_payments(id) ON DELETE CASCADE,
                    token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (payment_id, token_hash)
                );
                CREATE TRIGGER IF NOT EXISTS simulated_payments_valid_transition
                BEFORE UPDATE OF status ON simulated_payments
                WHEN NOT (
                    OLD.status = 'PENDING'
                    AND NEW.status IN ('PAID_SIMULATED', 'PAYMENT_FAILED', 'EXPIRED')
                )
                BEGIN
                    SELECT RAISE(ABORT, 'invalid simulated payment state transition');
                END;
                CREATE INDEX IF NOT EXISTS simulated_payments_order_id_idx
                    ON simulated_payments(order_id, id);
                CREATE UNIQUE INDEX IF NOT EXISTS simulated_payments_one_pending_order_idx
                    ON simulated_payments(order_id)
                    WHERE status = 'PENDING';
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

    @classmethod
    def _audit(
        cls,
        connection: sqlite3.Connection,
        *,
        actor_type: str,
        actor_id: str,
        action: str,
        payment_id: int | None,
        order_id: int | None,
        request_id: str,
        result: str,
        before: dict[str, object] | None = None,
        status: str | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO audit_logs
                (actor_type, actor_id, action, entity_type, entity_id,
                 before_json, after_json, request_id, created_at)
            VALUES (?, ?, ?, 'simulated_payment', ?, ?, ?, ?, ?)
            """,
            (
                actor_type,
                actor_id,
                action,
                str(payment_id) if payment_id is not None else None,
                cls._json(before),
                cls._json(
                    {
                        "payment_id": payment_id,
                        "order_id": order_id,
                        "result": result,
                        "status": status,
                    }
                ),
                request_id,
                cls._now(),
            ),
        )

    @staticmethod
    def _payment(row: sqlite3.Row) -> dict[str, object]:
        return {
            "id": int(row["id"]),
            "order_id": int(row["order_id"]),
            "amount_paise": int(row["amount_paise"]),
            "status": str(row["status"]),
            "simulated_reference": str(row["simulated_reference"]),
            "created_at": str(row["created_at"]),
            "expires_at": str(row["expires_at"]),
            "decided_at": (
                str(row["decided_at"]) if row["decided_at"] is not None else None
            ),
        }

    @staticmethod
    def _is_expired(row: sqlite3.Row, now: str) -> bool:
        return datetime.fromisoformat(row["expires_at"]) <= datetime.fromisoformat(now)

    @classmethod
    def _expire(
        cls,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
        *,
        actor_type: str,
        actor_id: str,
        request_id: str,
        now: str,
    ) -> None:
        expired_at = str(row["expires_at"])
        connection.execute(
            """
            UPDATE simulated_payments
            SET status = 'EXPIRED', decided_at = ?
            WHERE id = ? AND status = 'PENDING'
            """,
            (expired_at, row["id"]),
        )
        connection.execute(
            "DELETE FROM simulated_payment_action_tokens WHERE payment_id = ?",
            (row["id"],),
        )
        cls._audit(
            connection,
            actor_type=actor_type,
            actor_id=actor_id,
            action="payment.expired",
            payment_id=int(row["id"]),
            order_id=int(row["order_id"]),
            request_id=request_id,
            result="EXPIRED",
            before={"status": "PENDING"},
            status="EXPIRED",
        )

    @staticmethod
    def _reservation_matches_order(
        connection: sqlite3.Connection, order_id: int
    ) -> bool:
        expected = {
            int(row["product_id"]): int(row["quantity"])
            for row in connection.execute(
                """
                SELECT product_id, SUM(quantity) AS quantity
                FROM order_items
                WHERE order_id = ?
                GROUP BY product_id
                """,
                (order_id,),
            ).fetchall()
        }
        actual = {
            int(row["product_id"]): int(row["quantity"])
            for row in connection.execute(
                """
                SELECT product_id, quantity
                FROM stock_reservations
                WHERE order_id = ?
                """,
                (order_id,),
            ).fetchall()
        }
        return bool(expected) and expected == actual

    def create_session(
        self,
        *,
        order_id: int,
        idempotency_key: UUID,
        simulated_reference: str,
        action_token_hash: str | None,
        now: str,
        expires_at: str,
        demo_mode_active: bool,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> tuple[dict[str, object], bool]:
        key = str(idempotency_key)
        with self._write_connection() as connection:
            existing = connection.execute(
                "SELECT * FROM simulated_payments WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
            if existing is not None:
                if int(existing["order_id"]) != order_id:
                    raise PaymentIdempotencyConflictError(
                        "This request key is already associated with another order."
                    )
                if (
                    existing["status"] == "PENDING"
                    and self._is_expired(existing, now)
                ):
                    self._expire(
                        connection,
                        existing,
                        actor_type="system",
                        actor_id="payment_expiry",
                        request_id=request_id,
                        now=now,
                    )
                    existing = connection.execute(
                        "SELECT * FROM simulated_payments WHERE id = ?",
                        (existing["id"],),
                    ).fetchone()
                elif existing["status"] == "PENDING" and demo_mode_active:
                    connection.execute(
                        "DELETE FROM simulated_payment_action_tokens WHERE payment_id = ?",
                        (existing["id"],),
                    )
                    connection.execute(
                        """
                        INSERT INTO simulated_payment_action_tokens
                            (payment_id, token_hash, created_at)
                        VALUES (?, ?, ?)
                        """,
                        (existing["id"], action_token_hash, now),
                    )
                return self._payment(existing), True

            order = connection.execute(
                "SELECT status, total_paise FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if order is None:
                raise PaymentOrderNotFoundError(f"Order {order_id} was not found.")
            if order["status"] != "confirmed":
                raise PaymentOrderStateError(
                    "A payment session requires a confirmed order."
                )
            total_paise = int(order["total_paise"])
            if total_paise > MAX_SAFE_JSON_INTEGER:
                raise PaymentOrderStateError(
                    "The confirmed order amount exceeds the supported safe integer range."
                )
            if not self._reservation_matches_order(connection, order_id):
                raise PaymentOrderStateError(
                    "The confirmed order does not have an intact stock reservation."
                )

            paid_payment = connection.execute(
                """
                SELECT 1 FROM simulated_payments
                WHERE order_id = ? AND status = 'PAID_SIMULATED'
                LIMIT 1
                """,
                (order_id,),
            ).fetchone()
            if paid_payment is not None:
                raise PaymentOrderStateError(
                    "This order already has a simulated-success payment."
                )

            active = connection.execute(
                """
                SELECT * FROM simulated_payments
                WHERE order_id = ? AND status = 'PENDING'
                """,
                (order_id,),
            ).fetchone()
            if active is not None:
                if self._is_expired(active, now):
                    self._expire(
                        connection,
                        active,
                        actor_type="system",
                        actor_id="payment_expiry",
                        request_id=request_id,
                        now=now,
                    )
                else:
                    raise ActivePaymentExistsError(
                        "This order already has an active payment session."
                    )

            cursor = connection.execute(
                """
                INSERT INTO simulated_payments
                    (order_id, amount_paise, status, simulated_reference,
                     idempotency_key, created_at, expires_at, decided_at)
                VALUES (?, ?, 'PENDING', ?, ?, ?, ?, NULL)
                """,
                (
                    order_id,
                    total_paise,
                    simulated_reference,
                    key,
                    now,
                    expires_at,
                ),
            )
            payment_id = int(cursor.lastrowid)
            if action_token_hash is not None:
                connection.execute(
                    """
                    INSERT INTO simulated_payment_action_tokens
                        (payment_id, token_hash, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (payment_id, action_token_hash, now),
                )
            self._audit(
                connection,
                actor_type=actor_type,
                actor_id=actor_id,
                action="payment.session_created",
                payment_id=payment_id,
                order_id=order_id,
                request_id=request_id,
                result="CREATED",
                status="PENDING",
            )
            row = connection.execute(
                "SELECT * FROM simulated_payments WHERE id = ?", (payment_id,)
            ).fetchone()
            return self._payment(row), False

    def get_session(
        self,
        payment_id: int,
        *,
        now: str,
        request_id: str,
    ) -> dict[str, object]:
        with self._write_connection() as connection:
            row = connection.execute(
                "SELECT * FROM simulated_payments WHERE id = ?", (payment_id,)
            ).fetchone()
            if row is None:
                raise PaymentNotFoundError(f"Payment {payment_id} was not found.")
            if row["status"] == "PENDING" and self._is_expired(row, now):
                self._expire(
                    connection,
                    row,
                    actor_type="system",
                    actor_id="payment_expiry",
                    request_id=request_id,
                    now=now,
                )
                row = connection.execute(
                    "SELECT * FROM simulated_payments WHERE id = ?", (payment_id,)
                ).fetchone()
            return self._payment(row)

    def complete_session(
        self,
        *,
        payment_id: int,
        expected_order_id: int | None,
        action: PaymentAction,
        action_token_hash: str,
        now: str,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> dict[str, object]:
        with self._write_connection() as connection:
            row = connection.execute(
                "SELECT * FROM simulated_payments WHERE id = ?", (payment_id,)
            ).fetchone()
            if row is None:
                raise PaymentNotFoundError(f"Payment {payment_id} was not found.")
            order_id = int(row["order_id"])
            if expected_order_id is not None and order_id != expected_order_id:
                raise PaymentOrderMismatchError(
                    "The payment does not belong to the supplied order."
                )
            token_rows = connection.execute(
                """
                SELECT token_hash FROM simulated_payment_action_tokens
                WHERE payment_id = ?
                """,
                (payment_id,),
            ).fetchall()
            if not any(
                hmac.compare_digest(str(token["token_hash"]), action_token_hash)
                for token in token_rows
            ):
                raise InvalidSimulationTokenError(
                    "The simulation action token is invalid."
                )
            if row["status"] != "PENDING":
                raise PaymentAlreadyFinalizedError(
                    "This payment session has already been finalized."
                )
            if self._is_expired(row, now):
                self._expire(
                    connection,
                    row,
                    actor_type="system",
                    actor_id="payment_expiry",
                    request_id=request_id,
                    now=now,
                )
                expired = connection.execute(
                    "SELECT * FROM simulated_payments WHERE id = ?", (payment_id,)
                ).fetchone()
                return self._payment(expired)

            order = connection.execute(
                "SELECT status FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            if order is None:
                raise PaymentOrderNotFoundError(f"Order {order_id} was not found.")
            if order["status"] != "confirmed" or not self._reservation_matches_order(
                connection, order_id
            ):
                raise PaymentOrderStateError(
                    "The associated order is no longer awaiting payment."
                )

            status = "PAID_SIMULATED" if action == "success" else "PAYMENT_FAILED"
            decided_at = self._now()
            connection.execute(
                """
                UPDATE simulated_payments
                SET status = ?, decided_at = ?
                WHERE id = ? AND status = 'PENDING'
                """,
                (status, decided_at, payment_id),
            )
            connection.execute(
                "DELETE FROM simulated_payment_action_tokens WHERE payment_id = ?",
                (payment_id,),
            )
            self._audit(
                connection,
                actor_type=actor_type,
                actor_id=actor_id,
                action=(
                    "payment.success_simulated"
                    if action == "success"
                    else "payment.failure_simulated"
                ),
                payment_id=payment_id,
                order_id=order_id,
                request_id=request_id,
                result=status,
                before={"status": "PENDING"},
                status=status,
            )
            completed = connection.execute(
                "SELECT * FROM simulated_payments WHERE id = ?", (payment_id,)
            ).fetchone()
            return self._payment(completed)

    def record_rejected_action(
        self,
        *,
        action: str,
        result: str,
        payment_id: int | None,
        order_id: int | None,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> None:
        with self._write_connection() as connection:
            self._audit(
                connection,
                actor_type=actor_type,
                actor_id=actor_id,
                action="payment.action_rejected",
                payment_id=payment_id,
                order_id=order_id,
                request_id=request_id,
                result=f"{action}:{result}",
            )
