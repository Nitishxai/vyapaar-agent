import hmac
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator
from uuid import UUID

from nitrostack import injectable

from apps.mcp_server.billing.invoice_schemas import (
    InvoiceLineItem,
    InvoiceMetadataOutput,
    InvoiceRecord,
)
from apps.mcp_server.orders.order_repository import OrderRepository


class InvoiceRepositoryError(ValueError):
    code = "INVOICE_ERROR"


class InvoiceOrderNotFoundError(InvoiceRepositoryError):
    code = "ORDER_NOT_FOUND"


class InvoicePaymentNotFoundError(InvoiceRepositoryError):
    code = "PAYMENT_NOT_FOUND"


class InvoicePaymentOrderMismatchError(InvoiceRepositoryError):
    code = "PAYMENT_ORDER_MISMATCH"


class InvalidPaymentReferenceError(InvoiceRepositoryError):
    code = "INVALID_PAYMENT_REFERENCE"


class InvalidPaymentAuthorizationError(InvoiceRepositoryError):
    code = "INVALID_PAYMENT_AUTHORIZATION"


class InvoiceOrderNotFinalizedError(InvoiceRepositoryError):
    code = "ORDER_NOT_FINALIZED"


class InvoicePaymentNotPaidError(InvoiceRepositoryError):
    code = "PAYMENT_NOT_PAID"


class InvoiceStockNotFinalizedError(InvoiceRepositoryError):
    code = "STOCK_NOT_FINALIZED"


class InvoiceNotFoundError(InvoiceRepositoryError):
    code = "INVOICE_NOT_FOUND"


class InvalidInvoiceTokenError(InvoiceRepositoryError):
    code = "INVALID_INVOICE_TOKEN"


class InvoiceTokenExpiredError(InvoiceRepositoryError):
    code = "INVOICE_TOKEN_EXPIRED"


@injectable(deps=[OrderRepository])
class InvoiceRepository:
    def __init__(self, orders: OrderRepository) -> None:
        self.database_path = orders.database_path
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS invoices (
                    invoice_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_number TEXT NOT NULL UNIQUE,
                    order_id INTEGER NOT NULL UNIQUE
                        REFERENCES orders(order_id) ON DELETE RESTRICT,
                    payment_id INTEGER NOT NULL UNIQUE
                        REFERENCES simulated_payments(id) ON DELETE RESTRICT,
                    subtotal_paise INTEGER NOT NULL CHECK (subtotal_paise >= 0),
                    tax_paise INTEGER NOT NULL DEFAULT 0 CHECK (tax_paise >= 0),
                    total_paise INTEGER NOT NULL
                        CHECK (total_paise >= 0 AND total_paise = subtotal_paise + tax_paise),
                    shop_name TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    payment_status TEXT NOT NULL CHECK (payment_status = 'PAID_SIMULATED'),
                    payment_reference TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS invoices_order_id_idx
                    ON invoices(order_id);
                CREATE TABLE IF NOT EXISTS invoice_access_tokens (
                    token_hash TEXT PRIMARY KEY,
                    invoice_id INTEGER NOT NULL
                        REFERENCES invoices(invoice_id) ON DELETE CASCADE,
                    order_id INTEGER NOT NULL
                        REFERENCES orders(order_id) ON DELETE RESTRICT,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                );
                CREATE INDEX IF NOT EXISTS invoice_access_tokens_order_idx
                    ON invoice_access_tokens(order_id, expires_at);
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

    @staticmethod
    def _shop_name() -> str:
        return os.environ.get("VYAPAAR_SHOP_NAME", "Vyapaar Agent").strip() or "Vyapaar Agent"

    @staticmethod
    def _shop_details() -> str:
        return (
            os.environ.get(
                "VYAPAAR_SHOP_DETAILS",
                "Local Retail Operations | Demo / Business Record",
            ).strip()
            or "Local Retail Operations | Demo / Business Record"
        )

    @staticmethod
    def _customer_name(order_id: int) -> str:
        return f"Walk-in Customer (Order #{order_id})"

    @staticmethod
    def _customer_details(order_id: int) -> str:
        return f"Local Counter / Web Order #{order_id}"

    @classmethod
    def _audit(
        cls,
        connection: sqlite3.Connection,
        *,
        actor_type: str,
        actor_id: str,
        action: str,
        order_id: int | None,
        invoice_id: int | None,
        request_id: str,
        result: str,
        now: str | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO audit_logs
                (actor_type, actor_id, action, entity_type, entity_id,
                 before_json, after_json, request_id, created_at)
            VALUES (?, ?, ?, 'invoice', ?, NULL, ?, ?, ?)
            """,
            (
                actor_type,
                actor_id,
                action,
                str(invoice_id) if invoice_id is not None else None,
                cls._json(
                    {
                        "invoice_id": invoice_id,
                        "order_id": order_id,
                        "result": result,
                    }
                ),
                request_id,
                now or cls._now(),
            ),
        )

    def _verify_finalized_order_and_payment(
        self,
        connection: sqlite3.Connection,
        *,
        order_id: int,
        payment_id: int | None = None,
        simulated_reference: str | None = None,
        payment_idempotency_key: UUID | None = None,
    ) -> tuple[sqlite3.Row, sqlite3.Row]:
        if not self._table_exists(connection, "orders"):
            raise InvoiceOrderNotFoundError(f"Order {order_id} was not found.")
        order = connection.execute(
            "SELECT order_id, status, total_paise FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchone()
        if order is None:
            raise InvoiceOrderNotFoundError(f"Order {order_id} was not found.")

        if not self._table_exists(connection, "simulated_payments"):
            raise InvoicePaymentNotFoundError("No simulated payment was found.")

        if payment_id is not None:
            payment = connection.execute(
                """
                SELECT id, order_id, amount_paise, status, simulated_reference,
                       idempotency_key
                FROM simulated_payments
                WHERE id = ?
                """,
                (payment_id,),
            ).fetchone()
            if payment is None:
                raise InvoicePaymentNotFoundError(
                    f"Payment {payment_id} was not found."
                )
            if int(payment["order_id"]) != order_id:
                raise InvoicePaymentOrderMismatchError(
                    "The payment does not belong to the supplied order."
                )
            if simulated_reference is not None and not hmac.compare_digest(
                str(payment["simulated_reference"]), simulated_reference
            ):
                raise InvalidPaymentReferenceError(
                    "The payment reference does not match the order payment."
                )
            if payment_idempotency_key is not None and not hmac.compare_digest(
                str(payment["idempotency_key"]), str(payment_idempotency_key)
            ):
                raise InvalidPaymentAuthorizationError(
                    "You are not authorized to access an invoice for this order."
                )
        else:
            payment = connection.execute(
                """
                SELECT id, order_id, amount_paise, status, simulated_reference,
                       idempotency_key
                FROM simulated_payments
                WHERE order_id = ? AND status = 'PAID_SIMULATED'
                ORDER BY id DESC
                LIMIT 1
                """,
                (order_id,),
            ).fetchone()
            if payment is None:
                raise InvoicePaymentNotPaidError(
                    f"Order {order_id} does not have a PAID_SIMULATED payment."
                )

        if str(payment["status"]) != "PAID_SIMULATED":
            raise InvoicePaymentNotPaidError(
                f"Payment {payment['id']} has status {payment['status']}; "
                "invoices require PAID_SIMULATED."
            )

        if str(order["status"]) != "paid":
            raise InvoiceOrderNotFinalizedError(
                f"Order {order_id} is in state {order['status']}; "
                "invoices require committed stock finalization."
            )

        if not self._table_exists(connection, "stock_movements"):
            raise InvoiceStockNotFinalizedError(
                f"Order {order_id} has no committed stock finalization movement."
            )
        movement = connection.execute(
            """
            SELECT 1 FROM stock_movements
            WHERE order_id = ? AND payment_id = ? AND movement_type = 'ORDER_FINALIZED'
            LIMIT 1
            """,
            (order_id, int(payment["id"])),
        ).fetchone()
        if movement is None:
            raise InvoiceStockNotFinalizedError(
                f"Order {order_id} has no committed stock finalization movement."
            )

        if self._table_exists(connection, "stock_reservations"):
            unconsumed = connection.execute(
                "SELECT 1 FROM stock_reservations WHERE order_id = ? LIMIT 1",
                (order_id,),
            ).fetchone()
            if unconsumed is not None:
                raise InvoiceStockNotFinalizedError(
                    f"Order {order_id} still has unconsumed stock reservations."
                )

        return order, payment

    def issue_or_get_invoice(
        self,
        *,
        order_id: int,
        payment_id: int,
        simulated_reference: str,
        payment_idempotency_key: UUID,
        access_token_hash: str,
        token_expires_at: str,
        actor_type: str,
        actor_id: str,
        request_id: str,
        now: str | None = None,
    ) -> InvoiceMetadataOutput:
        current_time = now or self._now()
        with self._write_connection() as connection:
            order, payment = self._verify_finalized_order_and_payment(
                connection,
                order_id=order_id,
                payment_id=payment_id,
                simulated_reference=simulated_reference,
                payment_idempotency_key=payment_idempotency_key,
            )

            items = connection.execute(
                """
                SELECT line_total_paise FROM order_items WHERE order_id = ?
                """,
                (order_id,),
            ).fetchall()
            if not items:
                raise InvoiceOrderNotFinalizedError(
                    f"Order {order_id} has no persisted line items."
                )
            items_total = sum(int(row["line_total_paise"]) for row in items)
            order_total = int(order["total_paise"])
            payment_total = int(payment["amount_paise"])
            if items_total != order_total or order_total != payment_total:
                raise sqlite3.DatabaseError(
                    "Authoritative order, item, and payment totals do not match."
                )

            existing = connection.execute(
                "SELECT * FROM invoices WHERE order_id = ?", (order_id,)
            ).fetchone()
            if existing is not None:
                if (
                    int(existing["payment_id"]) != payment_id
                    or int(existing["total_paise"]) != order_total
                ):
                    raise sqlite3.DatabaseError(
                        "Existing invoice does not match authoritative order/payment."
                    )
                invoice_id = int(existing["invoice_id"])
                connection.execute(
                    """
                    INSERT INTO invoice_access_tokens
                        (token_hash, invoice_id, order_id, created_at, expires_at, revoked_at)
                    VALUES (?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        access_token_hash,
                        invoice_id,
                        order_id,
                        current_time,
                        token_expires_at,
                    ),
                )
                self._audit(
                    connection,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    action="invoice.accessed",
                    order_id=order_id,
                    invoice_id=invoice_id,
                    request_id=request_id,
                    result="EXISTING",
                    now=current_time,
                )
                return InvoiceMetadataOutput(
                    invoice_id=invoice_id,
                    invoice_number=str(existing["invoice_number"]),
                    order_id=int(existing["order_id"]),
                    payment_id=int(existing["payment_id"]),
                    subtotal_paise=int(existing["subtotal_paise"]),
                    tax_paise=int(existing["tax_paise"]),
                    total_paise=int(existing["total_paise"]),
                    shop_name=str(existing["shop_name"]),
                    customer_name=str(existing["customer_name"]),
                    payment_status="PAID_SIMULATED",
                    payment_reference=str(existing["payment_reference"]),
                    created_at=str(existing["created_at"]),
                    token_expires_at=token_expires_at,
                )

            year = datetime.now(timezone.utc).year
            invoice_number = f"INV-{year}-{order_id:06d}"
            shop_name = self._shop_name()
            customer_name = self._customer_name(order_id)
            cursor = connection.execute(
                """
                INSERT INTO invoices
                    (invoice_number, order_id, payment_id, subtotal_paise, tax_paise,
                     total_paise, shop_name, customer_name, payment_status,
                     payment_reference, created_at)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?, 'PAID_SIMULATED', ?, ?)
                """,
                (
                    invoice_number,
                    order_id,
                    payment_id,
                    order_total,
                    order_total,
                    shop_name,
                    customer_name,
                    str(payment["simulated_reference"]),
                    current_time,
                ),
            )
            invoice_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO invoice_access_tokens
                    (token_hash, invoice_id, order_id, created_at, expires_at, revoked_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (
                    access_token_hash,
                    invoice_id,
                    order_id,
                    current_time,
                    token_expires_at,
                ),
            )
            self._audit(
                connection,
                actor_type=actor_type,
                actor_id=actor_id,
                action="invoice.issued",
                order_id=order_id,
                invoice_id=invoice_id,
                request_id=request_id,
                result="ISSUED",
                now=current_time,
            )
            return InvoiceMetadataOutput(
                invoice_id=invoice_id,
                invoice_number=invoice_number,
                order_id=order_id,
                payment_id=payment_id,
                subtotal_paise=order_total,
                tax_paise=0,
                total_paise=order_total,
                shop_name=shop_name,
                customer_name=customer_name,
                payment_status="PAID_SIMULATED",
                payment_reference=str(payment["simulated_reference"]),
                created_at=current_time,
                token_expires_at=token_expires_at,
            )

    def authorize_and_load_for_pdf(
        self,
        *,
        order_id: int,
        access_token_hash: str,
        actor_type: str,
        actor_id: str,
        request_id: str,
        now: str | None = None,
    ) -> InvoiceRecord:
        current_time = now or self._now()
        with self._write_connection() as connection:
            order, payment = self._verify_finalized_order_and_payment(
                connection, order_id=order_id
            )
            invoice = connection.execute(
                "SELECT * FROM invoices WHERE order_id = ?", (order_id,)
            ).fetchone()
            if invoice is None:
                raise InvoiceNotFoundError(
                    f"Invoice for order {order_id} has not been generated."
                )

            token_row = connection.execute(
                """
                SELECT token_hash, invoice_id, order_id, expires_at, revoked_at
                FROM invoice_access_tokens
                WHERE token_hash = ?
                """,
                (access_token_hash,),
            ).fetchone()
            if (
                token_row is None
                or token_row["revoked_at"] is not None
                or int(token_row["order_id"]) != order_id
                or int(token_row["invoice_id"]) != int(invoice["invoice_id"])
                or not hmac.compare_digest(str(token_row["token_hash"]), access_token_hash)
            ):
                raise InvalidInvoiceTokenError(
                    "You are not authorized to download this invoice."
                )
            if datetime.fromisoformat(str(token_row["expires_at"])) <= datetime.fromisoformat(
                current_time
            ):
                raise InvoiceTokenExpiredError(
                    "The invoice access token has expired. Request a new invoice session."
                )

            if (
                int(invoice["payment_id"]) != int(payment["id"])
                or int(invoice["total_paise"]) != int(order["total_paise"])
            ):
                raise sqlite3.DatabaseError(
                    "Stored invoice does not match authoritative order/payment."
                )

            line_rows = connection.execute(
                """
                SELECT product_id, product_name_snapshot, unit_snapshot,
                       quantity, unit_price_paise, line_total_paise
                FROM order_items
                WHERE order_id = ?
                ORDER BY order_item_id
                """,
                (order_id,),
            ).fetchall()
            if not line_rows:
                raise InvoiceOrderNotFinalizedError(
                    f"Order {order_id} has no line items."
                )
            if sum(int(row["line_total_paise"]) for row in line_rows) != int(
                invoice["total_paise"]
            ):
                raise sqlite3.DatabaseError(
                    "Stored invoice total does not match order line items."
                )

            self._audit(
                connection,
                actor_type=actor_type,
                actor_id=actor_id,
                action="invoice.downloaded",
                order_id=order_id,
                invoice_id=int(invoice["invoice_id"]),
                request_id=request_id,
                result="DOWNLOADED",
                now=current_time,
            )

            return InvoiceRecord(
                invoice_id=int(invoice["invoice_id"]),
                invoice_number=str(invoice["invoice_number"]),
                order_id=int(invoice["order_id"]),
                payment_id=int(invoice["payment_id"]),
                subtotal_paise=int(invoice["subtotal_paise"]),
                tax_paise=int(invoice["tax_paise"]),
                total_paise=int(invoice["total_paise"]),
                shop_name=str(invoice["shop_name"]),
                shop_details=self._shop_details(),
                customer_name=str(invoice["customer_name"]),
                customer_details=self._customer_details(order_id),
                payment_status="PAID_SIMULATED",
                payment_reference=str(invoice["payment_reference"]),
                created_at=str(invoice["created_at"]),
                items=[
                    InvoiceLineItem(
                        product_id=int(row["product_id"]),
                        product_name=str(row["product_name_snapshot"]),
                        unit=(
                            str(row["unit_snapshot"])
                            if row["unit_snapshot"] is not None
                            else None
                        ),
                        quantity=int(row["quantity"]),
                        unit_price_paise=int(row["unit_price_paise"]),
                        line_total_paise=int(row["line_total_paise"]),
                    )
                    for row in line_rows
                ],
            )

    def record_rejected_action(
        self,
        *,
        action: str,
        result: str,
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
                action="invoice.action_rejected",
                order_id=order_id,
                invoice_id=None,
                request_id=request_id,
                result=f"{action}:{result}",
            )
