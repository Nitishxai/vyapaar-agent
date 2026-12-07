import json
import sqlite3
from contextlib import contextmanager
from typing import Generator, Literal

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository

OrderStatusFilter = Literal["draft", "confirmed", "paid", "cancelled"]


@injectable(deps=[ProductRepository])
class DashboardRepository:
    def __init__(self, products: ProductRepository) -> None:
        self.database_path = products.database_path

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
    def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
        row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def get_summary(self) -> dict[str, object]:
        with self._connection() as connection:
            total_products = 0
            low_stock_count = 0
            if self._table_exists(connection, "products"):
                row = connection.execute(
                    """
                    SELECT COUNT(*) AS total,
                           COALESCE(SUM(CASE WHEN stock_quantity <= low_stock_threshold THEN 1 ELSE 0 END), 0) AS low_stock
                    FROM products
                    """
                ).fetchone()
                total_products = int(row["total"])
                low_stock_count = int(row["low_stock"])

            total_orders = 0
            completed_orders = 0
            pending_orders = 0
            cancelled_orders = 0
            draft_orders = 0
            confirmed_orders = 0
            if self._table_exists(connection, "orders"):
                row = connection.execute(
                    """
                    SELECT COUNT(*) AS total,
                           COALESCE(SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END), 0) AS paid,
                           COALESCE(SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END), 0) AS draft,
                           COALESCE(SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END), 0) AS confirmed,
                           COALESCE(SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END), 0) AS cancelled
                    FROM orders
                    """
                ).fetchone()
                total_orders = int(row["total"])
                completed_orders = int(row["paid"])
                draft_orders = int(row["draft"])
                confirmed_orders = int(row["confirmed"])
                pending_orders = draft_orders + confirmed_orders
                cancelled_orders = int(row["cancelled"])

            paid_simulated_count = 0
            pending_payment_count = 0
            failed_payment_count = 0
            expired_payment_count = 0
            paid_simulated_total_paise = 0
            if self._table_exists(connection, "simulated_payments"):
                row = connection.execute(
                    """
                    SELECT
                        COALESCE(SUM(CASE WHEN status = 'PAID_SIMULATED' THEN 1 ELSE 0 END), 0) AS paid_count,
                        COALESCE(SUM(CASE WHEN status = 'PENDING' THEN 1 ELSE 0 END), 0) AS pending_count,
                        COALESCE(SUM(CASE WHEN status = 'PAYMENT_FAILED' THEN 1 ELSE 0 END), 0) AS failed_count,
                        COALESCE(SUM(CASE WHEN status = 'EXPIRED' THEN 1 ELSE 0 END), 0) AS expired_count,
                        COALESCE(SUM(CASE WHEN status = 'PAID_SIMULATED' THEN amount_paise ELSE 0 END), 0) AS paid_total
                    FROM simulated_payments
                    """
                ).fetchone()
                paid_simulated_count = int(row["paid_count"])
                pending_payment_count = int(row["pending_count"])
                failed_payment_count = int(row["failed_count"])
                expired_payment_count = int(row["expired_count"])
                paid_simulated_total_paise = int(row["paid_total"])

            invoices_count = 0
            if self._table_exists(connection, "invoices"):
                invoices_count = int(
                    connection.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
                )

            audit_events_count = 0
            if self._table_exists(connection, "audit_logs"):
                audit_events_count = int(
                    connection.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
                )

            return {
                "total_orders": total_orders,
                "completed_orders": completed_orders,
                "pending_orders": pending_orders,
                "draft_orders": draft_orders,
                "confirmed_orders": confirmed_orders,
                "cancelled_orders": cancelled_orders,
                "total_products": total_products,
                "low_stock_count": low_stock_count,
                "paid_simulated_count": paid_simulated_count,
                "pending_payment_count": pending_payment_count,
                "failed_payment_count": failed_payment_count,
                "expired_payment_count": expired_payment_count,
                "paid_simulated_total_paise": paid_simulated_total_paise,
                "invoices_count": invoices_count,
                "pending_approvals_count": draft_orders + pending_payment_count,
                "audit_events_count": audit_events_count,
                "capabilities": {
                    "customers_table_available": False,
                    "ledger_implemented": False,
                    "agent_traces_implemented": False,
                    "supplier_approvals_implemented": False,
                },
            }

    def list_orders(
        self,
        *,
        status: OrderStatusFilter | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, object]:
        with self._connection() as connection:
            if not self._table_exists(connection, "orders"):
                return {"orders": [], "total": 0, "limit": limit, "offset": offset}

            where_clause = "WHERE status = ?" if status is not None else ""
            params: tuple[object, ...] = (status,) if status is not None else ()

            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM orders {where_clause}", params
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT order_id, status, total_paise, created_at, updated_at
                FROM orders
                {where_clause}
                ORDER BY order_id DESC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ).fetchall()

            order_ids = [int(row["order_id"]) for row in rows]
            items_by_order: dict[int, list[dict[str, object]]] = {
                oid: [] for oid in order_ids
            }
            if order_ids:
                placeholders = ",".join("?" for _ in order_ids)
                item_rows = connection.execute(
                    f"""
                    SELECT order_id, product_id, product_name_snapshot, unit_snapshot,
                           quantity, unit_price_paise, line_total_paise
                    FROM order_items
                    WHERE order_id IN ({placeholders})
                    ORDER BY order_id, order_item_id
                    """,
                    tuple(order_ids),
                ).fetchall()
                for item in item_rows:
                    items_by_order[int(item["order_id"])].append(
                        {
                            "product_id": int(item["product_id"]),
                            "product_name": str(item["product_name_snapshot"]),
                            "unit": (
                                str(item["unit_snapshot"])
                                if item["unit_snapshot"] is not None
                                else None
                            ),
                            "quantity": int(item["quantity"]),
                            "unit_price_paise": int(item["unit_price_paise"]),
                            "line_total_paise": int(item["line_total_paise"]),
                        }
                    )

            orders_list = [
                {
                    "order_id": int(row["order_id"]),
                    "status": str(row["status"]),
                    "total_paise": int(row["total_paise"]),
                    "customer_label": f"Walk-in Customer (Order #{int(row['order_id'])})",
                    "created_at": str(row["created_at"]),
                    "updated_at": str(row["updated_at"]),
                    "items": items_by_order[int(row["order_id"])],
                }
                for row in rows
            ]

            return {
                "orders": orders_list,
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def list_billing(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, object]:
        with self._connection() as connection:
            if not self._table_exists(connection, "simulated_payments"):
                return {"payments": [], "total": 0, "limit": limit, "offset": offset}

            where_clause = "WHERE p.status = ?" if status is not None else ""
            params: tuple[object, ...] = (status,) if status is not None else ()

            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM simulated_payments p {where_clause}",
                    params,
                ).fetchone()[0]
            )

            has_invoices = self._table_exists(connection, "invoices")
            invoice_select = (
                "i.invoice_id, i.invoice_number, i.created_at AS invoice_created_at"
                if has_invoices
                else "NULL AS invoice_id, NULL AS invoice_number, NULL AS invoice_created_at"
            )
            invoice_join = (
                "LEFT JOIN invoices i ON i.payment_id = p.id" if has_invoices else ""
            )

            rows = connection.execute(
                f"""
                SELECT p.id, p.order_id, p.amount_paise, p.status,
                       p.simulated_reference, p.created_at, p.expires_at, p.decided_at,
                       o.status AS order_status, o.total_paise AS order_total_paise,
                       {invoice_select}
                FROM simulated_payments p
                JOIN orders o ON o.order_id = p.order_id
                {invoice_join}
                {where_clause}
                ORDER BY p.id DESC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ).fetchall()

            payments_list = [
                {
                    "payment_id": int(row["id"]),
                    "order_id": int(row["order_id"]),
                    "amount_paise": int(row["amount_paise"]),
                    "status": str(row["status"]),
                    "simulated_reference": str(row["simulated_reference"]),
                    "created_at": str(row["created_at"]),
                    "expires_at": str(row["expires_at"]),
                    "decided_at": (
                        str(row["decided_at"]) if row["decided_at"] is not None else None
                    ),
                    "order_status": str(row["order_status"]),
                    "order_total_paise": int(row["order_total_paise"]),
                    "invoice_id": (
                        int(row["invoice_id"]) if row["invoice_id"] is not None else None
                    ),
                    "invoice_number": (
                        str(row["invoice_number"])
                        if row["invoice_number"] is not None
                        else None
                    ),
                    "invoice_created_at": (
                        str(row["invoice_created_at"])
                        if row["invoice_created_at"] is not None
                        else None
                    ),
                }
                for row in rows
            ]

            return {
                "payments": payments_list,
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def list_audit_events(
        self,
        *,
        entity_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, object]:
        with self._connection() as connection:
            if not self._table_exists(connection, "audit_logs"):
                return {"events": [], "total": 0, "limit": limit, "offset": offset}

            where_clause = "WHERE entity_type = ?" if entity_type is not None else ""
            params: tuple[object, ...] = (entity_type,) if entity_type is not None else ()

            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM audit_logs {where_clause}", params
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                SELECT id, actor_type, actor_id, action, entity_type, entity_id,
                       after_json, request_id, created_at
                FROM audit_logs
                {where_clause}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ).fetchall()

            events = []
            for row in rows:
                summary: dict[str, object] = {}
                try:
                    parsed = json.loads(str(row["after_json"]))
                    if isinstance(parsed, dict):
                        sensitive_terms = (
                            "token",
                            "secret",
                            "key",
                            "hash",
                            "password",
                            "authorization",
                        )
                        summary = {
                            k: v
                            for k, v in parsed.items()
                            if not any(term in k.lower() for term in sensitive_terms)
                        }
                except ValueError:
                    summary = {}
                events.append(
                    {
                        "id": int(row["id"]),
                        "actor_type": str(row["actor_type"]),
                        "actor_id": str(row["actor_id"]),
                        "action": str(row["action"]),
                        "entity_type": str(row["entity_type"]),
                        "entity_id": (
                            str(row["entity_id"]) if row["entity_id"] is not None else None
                        ),
                        "summary": summary,
                        "request_id": str(row["request_id"]),
                        "created_at": str(row["created_at"]),
                    }
                )

            return {
                "events": events,
                "total": total,
                "limit": limit,
                "offset": offset,
            }
