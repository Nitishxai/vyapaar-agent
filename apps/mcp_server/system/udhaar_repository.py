import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.system.migrations import MAX_SAFE_PAISE, run_migrations


class UdhaarError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@injectable(deps=[ProductRepository])
class UdhaarRepository:
    def __init__(
        self,
        products: ProductRepository | None = None,
        *,
        database_path: str | Path | None = None,
    ) -> None:
        if database_path is not None:
            self.database_path = Path(database_path).expanduser().resolve()
            run_migrations(self.database_path)
        elif products is not None:
            self.database_path = products.database_path
        else:
            self.database_path = ProductRepository().database_path

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _today_iso() -> str:
        return datetime.now(timezone.utc).date().isoformat()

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
    def _serialize_customer(row: sqlite3.Row, *, overdue_count: int = 0) -> dict[str, object]:
        outstanding = int(row["outstanding_paise"])
        return {
            "customer_id": int(row["customer_id"]),
            "name": str(row["name"]),
            "phone": str(row["phone"]),
            "credit_limit_paise": int(row["credit_limit_paise"]),
            "outstanding_paise": outstanding,
            "is_active": int(row["is_active"]) == 1,
            "is_overdue": outstanding > 0 and overdue_count > 0,
            "overdue_entries_count": overdue_count,
            "notes": str(row["notes"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    @staticmethod
    def _serialize_entry(row: sqlite3.Row, *, customer_name: str | None = None) -> dict[str, object]:
        return {
            "entry_id": int(row["entry_id"]),
            "customer_id": int(row["customer_id"]),
            "customer_name": customer_name or str(row["customer_name"]) if "customer_name" in row.keys() else None,
            "order_id": int(row["order_id"]) if row["order_id"] is not None else None,
            "entry_type": str(row["entry_type"]),
            "amount_paise": int(row["amount_paise"]),
            "balance_after_paise": int(row["balance_after_paise"]),
            "due_date": row["due_date"],
            "repayment_method": row["repayment_method"],
            "status": str(row["status"]),
            "idempotency_key": str(row["idempotency_key"]),
            "approved_by": str(row["approved_by"]),
            "notes": str(row["notes"]),
            "created_at": str(row["created_at"]),
        }

    def create_customer(
        self,
        *,
        name: str,
        phone: str = "",
        credit_limit_paise: int,
        notes: str = "",
        actor_id: str,
        request_id: str = "req_udhaar_cust",
    ) -> dict[str, object]:
        clean_name = name.strip()
        if not clean_name:
            raise UdhaarError("INVALID_CUSTOMER", "Customer name is required.", 400)
        if credit_limit_paise < 0 or credit_limit_paise > MAX_SAFE_PAISE:
            raise UdhaarError("INVALID_LIMIT", "Credit limit is out of range.", 400)

        now_iso = self._now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                INSERT INTO udhaar_customers (
                    name, phone, credit_limit_paise, outstanding_paise,
                    is_active, notes, created_at, updated_at
                )
                VALUES (?, ?, ?, 0, 1, ?, ?, ?)
                """,
                (clean_name[:120], phone.strip()[:32], credit_limit_paise, notes.strip()[:300], now_iso, now_iso),
            )
            customer_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO audit_logs (
                    actor_type, actor_id, action, entity_type, entity_id,
                    before_json, after_json, request_id, created_at
                )
                VALUES ('owner', ?, 'udhaar.customer_created', 'udhaar_customer', ?, NULL, ?, ?, ?)
                """,
                (
                    actor_id,
                    str(customer_id),
                    json.dumps({"credit_limit_paise": credit_limit_paise}, separators=(",", ":")),
                    request_id,
                    now_iso,
                ),
            )
            row = connection.execute(
                "SELECT * FROM udhaar_customers WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
        return self._serialize_customer(row, overdue_count=0)

    def list_customers(self, *, overdue_only: bool = False) -> list[dict[str, object]]:
        today_iso = self._today_iso()
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT c.*,
                       COALESCE((
                           SELECT COUNT(*)
                           FROM udhaar_ledger_entries e
                           WHERE e.customer_id = c.customer_id
                             AND e.entry_type = 'debit'
                             AND e.status = 'open'
                             AND e.due_date IS NOT NULL
                             AND e.due_date < ?
                       ), 0) AS overdue_count
                FROM udhaar_customers c
                ORDER BY c.outstanding_paise DESC, c.customer_id DESC
                """,
                (today_iso,),
            ).fetchall()
        customers = [
            self._serialize_customer(row, overdue_count=int(row["overdue_count"]))
            for row in rows
        ]
        if overdue_only:
            return [c for c in customers if c["is_overdue"]]
        return customers

    def list_ledger_entries(
        self, *, customer_id: int | None = None, limit: int = 100
    ) -> list[dict[str, object]]:
        safe_limit = max(1, min(limit, 300))
        with self._connection() as connection:
            if customer_id is not None:
                rows = connection.execute(
                    """
                    SELECT e.*, c.name AS customer_name
                    FROM udhaar_ledger_entries e
                    JOIN udhaar_customers c ON c.customer_id = e.customer_id
                    WHERE e.customer_id = ?
                    ORDER BY e.entry_id DESC
                    LIMIT ?
                    """,
                    (customer_id, safe_limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT e.*, c.name AS customer_name
                    FROM udhaar_ledger_entries e
                    JOIN udhaar_customers c ON c.customer_id = e.customer_id
                    ORDER BY e.entry_id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [self._serialize_entry(row) for row in rows]

    def record_credit_entry(
        self,
        *,
        customer_id: int,
        amount_paise: int,
        due_date: str | None,
        order_id: int | None,
        idempotency_key: str,
        approved_by: str,
        notes: str = "",
        request_id: str = "req_udhaar_debit",
    ) -> dict[str, object]:
        if amount_paise <= 0 or amount_paise > MAX_SAFE_PAISE:
            raise UdhaarError("INVALID_AMOUNT", "Credit amount must be positive.", 400)
        clean_due = due_date.strip()[:32] if due_date and due_date.strip() else None
        now_iso = self._now_iso()

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT e.*, c.name AS customer_name
                FROM udhaar_ledger_entries e
                JOIN udhaar_customers c ON c.customer_id = e.customer_id
                WHERE e.idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if (
                    int(existing["customer_id"]) == customer_id
                    and str(existing["entry_type"]) == "debit"
                    and int(existing["amount_paise"]) == amount_paise
                ):
                    return self._serialize_entry(existing)
                raise UdhaarError(
                    "IDEMPOTENCY_CONFLICT",
                    "Idempotency key already used for a different ledger entry.",
                    409,
                )

            customer = connection.execute(
                "SELECT * FROM udhaar_customers WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
            if customer is None or int(customer["is_active"]) != 1:
                raise UdhaarError("CUSTOMER_NOT_FOUND", "Active customer not found.", 404)

            if order_id is not None:
                order_row = connection.execute(
                    "SELECT order_id, status FROM orders WHERE order_id = ?",
                    (order_id,),
                ).fetchone()
                if order_row is None:
                    raise UdhaarError("ORDER_NOT_FOUND", "Associated order not found.", 404)
                if str(order_row["status"]) == "cancelled":
                    raise UdhaarError(
                        "ORDER_CANCELLED",
                        "Cannot record Udhaar credit against a cancelled order.",
                        409,
                    )

            new_balance = int(customer["outstanding_paise"]) + amount_paise
            credit_limit = int(customer["credit_limit_paise"])
            if new_balance > MAX_SAFE_PAISE or new_balance > credit_limit:
                raise UdhaarError(
                    "CREDIT_LIMIT_EXCEEDED",
                    f"Credit entry exceeds customer limit ({credit_limit} paise).",
                    409,
                )

            connection.execute(
                """
                UPDATE udhaar_customers
                SET outstanding_paise = ?, updated_at = ?
                WHERE customer_id = ?
                """,
                (new_balance, now_iso, customer_id),
            )
            cursor = connection.execute(
                """
                INSERT INTO udhaar_ledger_entries (
                    customer_id, order_id, entry_type, amount_paise, balance_after_paise,
                    due_date, repayment_method, status, idempotency_key,
                    approved_by, notes, created_at
                )
                VALUES (?, ?, 'debit', ?, ?, ?, NULL, 'open', ?, ?, ?, ?)
                """,
                (
                    customer_id,
                    order_id,
                    amount_paise,
                    new_balance,
                    clean_due,
                    idempotency_key,
                    approved_by,
                    notes.strip()[:300],
                    now_iso,
                ),
            )
            entry_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO audit_logs (
                    actor_type, actor_id, action, entity_type, entity_id,
                    before_json, after_json, request_id, created_at
                )
                VALUES ('owner', ?, 'udhaar.credit_recorded', 'udhaar_ledger_entry', ?, NULL, ?, ?, ?)
                """,
                (
                    approved_by,
                    str(entry_id),
                    json.dumps(
                        {
                            "customer_id": customer_id,
                            "amount_paise": amount_paise,
                            "balance_after_paise": new_balance,
                            "order_id": order_id,
                        },
                        separators=(",", ":"),
                    ),
                    request_id,
                    now_iso,
                ),
            )
            row = connection.execute(
                """
                SELECT e.*, c.name AS customer_name
                FROM udhaar_ledger_entries e
                JOIN udhaar_customers c ON c.customer_id = e.customer_id
                WHERE e.entry_id = ?
                """,
                (entry_id,),
            ).fetchone()
        return self._serialize_entry(row)

    def record_repayment(
        self,
        *,
        customer_id: int,
        amount_paise: int,
        repayment_method: str = "cash",
        order_id: int | None = None,
        idempotency_key: str,
        approved_by: str,
        notes: str = "",
        request_id: str = "req_udhaar_repay",
    ) -> dict[str, object]:
        if amount_paise <= 0 or amount_paise > MAX_SAFE_PAISE:
            raise UdhaarError("INVALID_AMOUNT", "Repayment amount must be positive.", 400)
        clean_method = repayment_method.strip().lower()[:32] or "cash"
        now_iso = self._now_iso()

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT e.*, c.name AS customer_name
                FROM udhaar_ledger_entries e
                JOIN udhaar_customers c ON c.customer_id = e.customer_id
                WHERE e.idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if (
                    int(existing["customer_id"]) == customer_id
                    and str(existing["entry_type"]) == "repayment"
                    and int(existing["amount_paise"]) == amount_paise
                ):
                    return self._serialize_entry(existing)
                raise UdhaarError(
                    "IDEMPOTENCY_CONFLICT",
                    "Idempotency key already used for a different repayment.",
                    409,
                )

            customer = connection.execute(
                "SELECT * FROM udhaar_customers WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
            if customer is None:
                raise UdhaarError("CUSTOMER_NOT_FOUND", "Customer not found.", 404)

            outstanding = int(customer["outstanding_paise"])
            if amount_paise > outstanding:
                raise UdhaarError(
                    "REPAYMENT_EXCEEDS_BALANCE",
                    f"Repayment ({amount_paise} paise) exceeds outstanding balance ({outstanding} paise).",
                    409,
                )

            if order_id is not None:
                order_row = connection.execute(
                    "SELECT order_id FROM orders WHERE order_id = ?",
                    (order_id,),
                ).fetchone()
                if order_row is None:
                    raise UdhaarError("ORDER_NOT_FOUND", "Associated order not found.", 404)

            new_balance = outstanding - amount_paise
            connection.execute(
                """
                UPDATE udhaar_customers
                SET outstanding_paise = ?, updated_at = ?
                WHERE customer_id = ?
                """,
                (new_balance, now_iso, customer_id),
            )
            if new_balance == 0:
                connection.execute(
                    """
                    UPDATE udhaar_ledger_entries
                    SET status = 'settled'
                    WHERE customer_id = ? AND entry_type = 'debit' AND status = 'open'
                    """,
                    (customer_id,),
                )
            elif order_id is not None:
                connection.execute(
                    """
                    UPDATE udhaar_ledger_entries
                    SET status = 'reconciled'
                    WHERE customer_id = ? AND order_id = ? AND entry_type = 'debit' AND status = 'open'
                    """,
                    (customer_id, order_id),
                )

            entry_status = "reconciled" if order_id is not None else "settled"
            cursor = connection.execute(
                """
                INSERT INTO udhaar_ledger_entries (
                    customer_id, order_id, entry_type, amount_paise, balance_after_paise,
                    due_date, repayment_method, status, idempotency_key,
                    approved_by, notes, created_at
                )
                VALUES (?, ?, 'repayment', ?, ?, NULL, ?, ?, ?, ?, ?, ?)
                """,
                (
                    customer_id,
                    order_id,
                    amount_paise,
                    new_balance,
                    clean_method,
                    entry_status,
                    idempotency_key,
                    approved_by,
                    notes.strip()[:300],
                    now_iso,
                ),
            )
            entry_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO audit_logs (
                    actor_type, actor_id, action, entity_type, entity_id,
                    before_json, after_json, request_id, created_at
                )
                VALUES ('owner', ?, 'udhaar.repayment_recorded', 'udhaar_ledger_entry', ?, NULL, ?, ?, ?)
                """,
                (
                    approved_by,
                    str(entry_id),
                    json.dumps(
                        {
                            "customer_id": customer_id,
                            "amount_paise": amount_paise,
                            "balance_after_paise": new_balance,
                            "repayment_method": clean_method,
                            "order_id": order_id,
                        },
                        separators=(",", ":"),
                    ),
                    request_id,
                    now_iso,
                ),
            )
            row = connection.execute(
                """
                SELECT e.*, c.name AS customer_name
                FROM udhaar_ledger_entries e
                JOIN udhaar_customers c ON c.customer_id = e.customer_id
                WHERE e.entry_id = ?
                """,
                (entry_id,),
            ).fetchone()
        return self._serialize_entry(row)
