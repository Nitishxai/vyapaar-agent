import json
import logging
import os
import sqlite3
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.system.migrations import run_migrations

logger = logging.getLogger(__name__)
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@injectable(deps=[ProductRepository])
class BusinessSummaryService:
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
    def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
        return (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            is not None
        )

    def get_business_summary(self) -> dict[str, object]:
        today_iso = self._today_iso()
        with self._connection() as connection:
            orders_stats = {
                "total_orders": 0,
                "draft_orders": 0,
                "confirmed_orders": 0,
                "completed_orders": 0,
                "cancelled_orders": 0,
                "paid_orders_total_paise": 0,
                "today_orders": 0,
                "today_paid_total_paise": 0,
            }
            daily_breakdown: list[dict[str, object]] = []
            if self._table_exists(connection, "orders"):
                row = connection.execute(
                    """
                    SELECT COUNT(*) AS total_orders,
                           COALESCE(SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END), 0) AS draft_orders,
                           COALESCE(SUM(CASE WHEN status = 'confirmed' THEN 1 ELSE 0 END), 0) AS confirmed_orders,
                           COALESCE(SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END), 0) AS completed_orders,
                           COALESCE(SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END), 0) AS cancelled_orders,
                           COALESCE(SUM(CASE WHEN status = 'paid' THEN total_paise ELSE 0 END), 0) AS paid_orders_total_paise,
                           COALESCE(SUM(CASE WHEN SUBSTR(created_at, 1, 10) = ? THEN 1 ELSE 0 END), 0) AS today_orders,
                           COALESCE(SUM(CASE WHEN status = 'paid' AND SUBSTR(created_at, 1, 10) = ? THEN total_paise ELSE 0 END), 0) AS today_paid_total_paise
                    FROM orders
                    """,
                    (today_iso, today_iso),
                ).fetchone()
                orders_stats = {k: int(row[k]) for k in orders_stats}

                day_rows = connection.execute(
                    """
                    SELECT SUBSTR(created_at, 1, 10) AS day,
                           COUNT(*) AS order_count,
                           COALESCE(SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END), 0) AS paid_count,
                           COALESCE(SUM(CASE WHEN status = 'paid' THEN total_paise ELSE 0 END), 0) AS paid_total_paise
                    FROM orders
                    GROUP BY SUBSTR(created_at, 1, 10)
                    ORDER BY day DESC
                    LIMIT 7
                    """
                ).fetchall()
                daily_breakdown = [
                    {
                        "date": str(r["day"]),
                        "order_count": int(r["order_count"]),
                        "paid_count": int(r["paid_count"]),
                        "paid_total_paise": int(r["paid_total_paise"]),
                    }
                    for r in day_rows
                ]

            payment_stats = {
                "paid_simulated_count": 0,
                "paid_simulated_total_paise": 0,
                "pending_payment_count": 0,
                "failed_payment_count": 0,
            }
            if self._table_exists(connection, "simulated_payments"):
                row = connection.execute(
                    """
                    SELECT COALESCE(SUM(CASE WHEN status = 'PAID_SIMULATED' THEN 1 ELSE 0 END), 0) AS paid_simulated_count,
                           COALESCE(SUM(CASE WHEN status = 'PAID_SIMULATED' THEN amount_paise ELSE 0 END), 0) AS paid_simulated_total_paise,
                           COALESCE(SUM(CASE WHEN status = 'PENDING' THEN 1 ELSE 0 END), 0) AS pending_payment_count,
                           COALESCE(SUM(CASE WHEN status = 'PAYMENT_FAILED' THEN 1 ELSE 0 END), 0) AS failed_payment_count
                    FROM simulated_payments
                    """
                ).fetchone()
                payment_stats = {k: int(row[k]) for k in payment_stats}

            inventory_stats = {
                "total_products": 0,
                "low_stock_count": 0,
                "inventory_valuation_paise": 0,
            }
            if self._table_exists(connection, "products"):
                row = connection.execute(
                    """
                    SELECT COUNT(*) AS total_products,
                           COALESCE(SUM(CASE WHEN stock_quantity <= low_stock_threshold THEN 1 ELSE 0 END), 0) AS low_stock_count,
                           COALESCE(SUM(price_paise * stock_quantity), 0) AS inventory_valuation_paise
                    FROM products
                    WHERE is_active = 1
                    """
                ).fetchone()
                inventory_stats = {k: int(row[k]) for k in inventory_stats}

            approval_stats = {
                "pending_supplier_approvals": 0,
                "approved_supplier_reorders": 0,
            }
            if self._table_exists(connection, "supplier_reorders"):
                row = connection.execute(
                    """
                    SELECT COALESCE(SUM(CASE WHEN status = 'pending_approval' THEN 1 ELSE 0 END), 0) AS pending_supplier_approvals,
                           COALESCE(SUM(CASE WHEN status = 'approved' THEN 1 ELSE 0 END), 0) AS approved_supplier_reorders
                    FROM supplier_reorders
                    """
                ).fetchone()
                approval_stats = {k: int(row[k]) for k in approval_stats}

            udhaar_stats = {
                "customers_count": 0,
                "total_outstanding_paise": 0,
                "overdue_customers_count": 0,
            }
            if self._table_exists(connection, "udhaar_customers"):
                row = connection.execute(
                    """
                    SELECT COUNT(*) AS customers_count,
                           COALESCE(SUM(outstanding_paise), 0) AS total_outstanding_paise
                    FROM udhaar_customers
                    WHERE is_active = 1
                    """
                ).fetchone()
                overdue_row = connection.execute(
                    """
                    SELECT COUNT(DISTINCT c.customer_id) AS overdue_customers_count
                    FROM udhaar_customers c
                    JOIN udhaar_ledger_entries e ON e.customer_id = c.customer_id
                    WHERE c.outstanding_paise > 0
                      AND e.entry_type = 'debit'
                      AND e.status = 'open'
                      AND e.due_date IS NOT NULL
                      AND e.due_date < ?
                    """,
                    (today_iso,),
                ).fetchone()
                udhaar_stats = {
                    "customers_count": int(row["customers_count"]),
                    "total_outstanding_paise": int(row["total_outstanding_paise"]),
                    "overdue_customers_count": int(overdue_row["overdue_customers_count"]),
                }

        return {
            "date_utc": today_iso,
            "generated_at": self._now_iso(),
            "orders": orders_stats,
            "payments": payment_stats,
            "inventory": inventory_stats,
            "supplier_approvals": approval_stats,
            "udhaar": udhaar_stats,
            "daily_breakdown": daily_breakdown,
        }

    def explain_summary(self, summary: dict[str, object]) -> dict[str, object]:
        base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
        model = os.environ.get("OLLAMA_MODEL", "llama3.2:3b").strip() or "llama3.2:3b"
        if not (
            base_url.startswith("http://127.0.0.1")
            or base_url.startswith("http://localhost")
        ):
            return {
                "available": False,
                "model": model,
                "narrative": None,
                "reason": "Non-loopback Ollama URL blocked by local security policy.",
            }

        prompt = (
            "You are a retail store assistant for an Indian kirana shop. "
            "Summarize these exact deterministic metrics in 3 concise bullet points. "
            "Do NOT invent any numbers, percentages, or facts not present in the JSON. "
            "All monetary amounts ending in _paise are integer paise (100 paise = 1 INR).\n\n"
            + json.dumps(summary, separators=(",", ":"))
        )
        payload = json.dumps(
            {
                "model": model,
                "stream": False,
                "messages": [{"role": "user", "content": prompt}],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with _NO_PROXY_OPENER.open(req, timeout=8) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            content = str(body.get("message", {}).get("content", "")).strip()
            if not content:
                return {
                    "available": False,
                    "model": model,
                    "narrative": None,
                    "reason": "Local Ollama returned an empty summary.",
                }
            return {
                "available": True,
                "model": model,
                "narrative": content[:1200],
                "reason": None,
            }
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return {
                "available": False,
                "model": model,
                "narrative": None,
                "reason": "Local Ollama is unavailable; deterministic SQLite metrics remain authoritative.",
            }
