import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Generator, Literal

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.system.migrations import MAX_SAFE_PAISE, run_migrations


class SupplierApprovalError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@injectable(deps=[ProductRepository])
class SupplierApprovalRepository:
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
    def _now() -> datetime:
        return datetime.now(timezone.utc)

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
    def _serialize(row: sqlite3.Row) -> dict[str, object]:
        return {
            "reorder_id": int(row["reorder_id"]),
            "product_id": int(row["product_id"]),
            "product_name_snapshot": str(row["product_name_snapshot"]),
            "sku_snapshot": str(row["sku_snapshot"]),
            "supplier_name": str(row["supplier_name"]),
            "current_stock_snapshot": int(row["current_stock_snapshot"]),
            "low_stock_threshold_snapshot": int(row["low_stock_threshold_snapshot"]),
            "recommended_qty": int(row["recommended_qty"]),
            "estimated_unit_cost_paise": int(row["estimated_unit_cost_paise"]),
            "estimated_total_paise": int(row["estimated_total_paise"]),
            "status": str(row["status"]),
            "idempotency_key": str(row["idempotency_key"]),
            "notes": str(row["notes"]),
            "expires_at": str(row["expires_at"]),
            "decided_by": row["decided_by"],
            "decision_note": row["decision_note"],
            "decided_at": row["decided_at"],
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _expire_stale_pending(
        self, connection: sqlite3.Connection, now_iso: str, request_id: str
    ) -> None:
        stale_rows = connection.execute(
            """
            SELECT reorder_id, product_id
            FROM supplier_reorders
            WHERE status = 'pending_approval' AND expires_at <= ?
            """,
            (now_iso,),
        ).fetchall()
        for row in stale_rows:
            reorder_id = int(row["reorder_id"])
            connection.execute(
                """
                UPDATE supplier_reorders
                SET status = 'expired', updated_at = ?
                WHERE reorder_id = ? AND status = 'pending_approval'
                """,
                (now_iso, reorder_id),
            )
            connection.execute(
                """
                INSERT INTO audit_logs (
                    actor_type, actor_id, action, entity_type, entity_id,
                    before_json, after_json, request_id, created_at
                )
                VALUES ('system', 'expiry_sweep', 'supplier_reorder.expired', 'supplier_reorder', ?, NULL, ?, ?, ?)
                """,
                (
                    str(reorder_id),
                    json.dumps({"product_id": int(row["product_id"])}, separators=(",", ":")),
                    request_id,
                    now_iso,
                ),
            )

    def list_recommendations(self) -> list[dict[str, object]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT product_id, name, sku, price_paise, stock_quantity, low_stock_threshold, unit
                FROM products
                WHERE is_active = 1 AND stock_quantity <= low_stock_threshold
                ORDER BY (low_stock_threshold - stock_quantity) DESC, product_id ASC
                """
            ).fetchall()
        recommendations: list[dict[str, object]] = []
        for row in rows:
            stock = int(row["stock_quantity"])
            threshold = int(row["low_stock_threshold"])
            recommended_qty = max(1, (threshold * 2) - stock) if threshold > 0 else 5
            unit_cost_paise = int(row["price_paise"])
            estimated_total = min(MAX_SAFE_PAISE, unit_cost_paise * recommended_qty)
            recommendations.append(
                {
                    "product_id": int(row["product_id"]),
                    "product_name": str(row["name"]),
                    "sku": str(row["sku"]),
                    "unit": str(row["unit"]),
                    "stock_quantity": stock,
                    "low_stock_threshold": threshold,
                    "recommended_qty": recommended_qty,
                    "estimated_unit_cost_paise": unit_cost_paise,
                    "estimated_total_paise": estimated_total,
                }
            )
        return recommendations

    def list_reorders(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
        request_id: str = "req_list",
    ) -> list[dict[str, object]]:
        now_iso = self._now().isoformat()
        safe_limit = max(1, min(limit, 200))
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._expire_stale_pending(connection, now_iso, request_id)
            if status in {"pending_approval", "approved", "rejected", "expired"}:
                rows = connection.execute(
                    """
                    SELECT * FROM supplier_reorders
                    WHERE status = ?
                    ORDER BY reorder_id DESC
                    LIMIT ?
                    """,
                    (status, safe_limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM supplier_reorders
                    ORDER BY reorder_id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [self._serialize(row) for row in rows]

    def create_draft(
        self,
        *,
        product_id: int,
        supplier_name: str,
        recommended_qty: int,
        estimated_unit_cost_paise: int,
        idempotency_key: str,
        actor_id: str,
        notes: str = "",
        ttl_hours: int = 48,
        request_id: str = "req_create",
    ) -> dict[str, object]:
        clean_supplier = supplier_name.strip()
        if not clean_supplier:
            raise SupplierApprovalError("INVALID_SUPPLIER", "Supplier name is required.", 400)
        if recommended_qty <= 0:
            raise SupplierApprovalError("INVALID_QUANTITY", "Reorder quantity must be positive.", 400)
        if estimated_unit_cost_paise < 0 or estimated_unit_cost_paise > MAX_SAFE_PAISE:
            raise SupplierApprovalError("INVALID_COST", "Estimated unit cost is out of range.", 400)
        total_paise = recommended_qty * estimated_unit_cost_paise
        if total_paise > MAX_SAFE_PAISE:
            raise SupplierApprovalError("INVALID_COST", "Estimated total exceeds safe range.", 400)

        now = self._now()
        now_iso = now.isoformat()
        expires_at = (now + timedelta(hours=max(1, min(ttl_hours, 720)))).isoformat()

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._expire_stale_pending(connection, now_iso, request_id)

            existing = connection.execute(
                "SELECT * FROM supplier_reorders WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if (
                    int(existing["product_id"]) == product_id
                    and int(existing["recommended_qty"]) == recommended_qty
                    and str(existing["supplier_name"]) == clean_supplier
                ):
                    return self._serialize(existing)
                raise SupplierApprovalError(
                    "IDEMPOTENCY_CONFLICT",
                    "Idempotency key already used for a different reorder draft.",
                    409,
                )

            product = connection.execute(
                """
                SELECT product_id, name, sku, stock_quantity, low_stock_threshold, is_active
                FROM products WHERE product_id = ?
                """,
                (product_id,),
            ).fetchone()
            if product is None or int(product["is_active"]) != 1:
                raise SupplierApprovalError("PRODUCT_NOT_FOUND", "Active product not found.", 404)

            duplicate_pending = connection.execute(
                """
                SELECT reorder_id FROM supplier_reorders
                WHERE product_id = ? AND status = 'pending_approval'
                """,
                (product_id,),
            ).fetchone()
            if duplicate_pending is not None:
                raise SupplierApprovalError(
                    "PENDING_APPROVAL_EXISTS",
                    "A pending reorder approval already exists for this product.",
                    409,
                )

            cursor = connection.execute(
                """
                INSERT INTO supplier_reorders (
                    product_id, product_name_snapshot, sku_snapshot, supplier_name,
                    current_stock_snapshot, low_stock_threshold_snapshot,
                    recommended_qty, estimated_unit_cost_paise, estimated_total_paise,
                    status, idempotency_key, notes, expires_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?, ?)
                """,
                (
                    product_id,
                    str(product["name"]),
                    str(product["sku"]),
                    clean_supplier,
                    int(product["stock_quantity"]),
                    int(product["low_stock_threshold"]),
                    recommended_qty,
                    estimated_unit_cost_paise,
                    total_paise,
                    idempotency_key,
                    notes.strip()[:300],
                    expires_at,
                    now_iso,
                    now_iso,
                ),
            )
            reorder_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO audit_logs (
                    actor_type, actor_id, action, entity_type, entity_id,
                    before_json, after_json, request_id, created_at
                )
                VALUES ('owner', ?, 'supplier_reorder.draft_created', 'supplier_reorder', ?, NULL, ?, ?, ?)
                """,
                (
                    actor_id,
                    str(reorder_id),
                    json.dumps(
                        {
                            "product_id": product_id,
                            "recommended_qty": recommended_qty,
                            "estimated_total_paise": total_paise,
                        },
                        separators=(",", ":"),
                    ),
                    request_id,
                    now_iso,
                ),
            )
            row = connection.execute(
                "SELECT * FROM supplier_reorders WHERE reorder_id = ?",
                (reorder_id,),
            ).fetchone()
        return self._serialize(row)

    def decide_reorder(
        self,
        *,
        reorder_id: int,
        decision: Literal["approved", "rejected"],
        decided_by: str,
        decision_note: str = "",
        request_id: str = "req_decide",
    ) -> dict[str, object]:
        now_iso = self._now().isoformat()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM supplier_reorders WHERE reorder_id = ?",
                (reorder_id,),
            ).fetchone()
            if row is None:
                raise SupplierApprovalError(
                    "REORDER_NOT_FOUND", "Supplier reorder draft not found.", 404
                )
            if str(row["status"]) != "pending_approval":
                raise SupplierApprovalError(
                    "ALREADY_DECIDED",
                    f"Supplier reorder is already {row['status']} and cannot be decided again.",
                    409,
                )
            if str(row["expires_at"]) <= now_iso:
                connection.execute(
                    """
                    UPDATE supplier_reorders
                    SET status = 'expired', updated_at = ?
                    WHERE reorder_id = ?
                    """,
                    (now_iso, reorder_id),
                )
                connection.execute(
                    """
                    INSERT INTO audit_logs (
                        actor_type, actor_id, action, entity_type, entity_id,
                        summary_json, request_id, created_at
                    )
                    VALUES ('owner', ?, 'supplier_reorder.expired_on_decide', 'supplier_reorder', ?, NULL, '{}', ?, ?)
                    """,
                    (decided_by, str(reorder_id), request_id, now_iso),
                )
                raise SupplierApprovalError(
                    "APPROVAL_EXPIRED",
                    "This supplier reorder draft has expired.",
                    409,
                )

            connection.execute(
                """
                UPDATE supplier_reorders
                SET status = ?, decided_by = ?, decision_note = ?,
                    decided_at = ?, updated_at = ?
                WHERE reorder_id = ? AND status = 'pending_approval'
                """,
                (
                    decision,
                    decided_by,
                    decision_note.strip()[:300],
                    now_iso,
                    now_iso,
                    reorder_id,
                ),
            )
            connection.execute(
                """
                INSERT INTO audit_logs (
                    actor_type, actor_id, action, entity_type, entity_id,
                    before_json, after_json, request_id, created_at
                )
                VALUES ('owner', ?, ?, 'supplier_reorder', ?, NULL, ?, ?, ?)
                """,
                (
                    decided_by,
                    f"supplier_reorder.{decision}",
                    str(reorder_id),
                    json.dumps(
                        {"product_id": int(row["product_id"]), "decision": decision},
                        separators=(",", ":"),
                    ),
                    request_id,
                    now_iso,
                ),
            )
            updated = connection.execute(
                "SELECT * FROM supplier_reorders WHERE reorder_id = ?",
                (reorder_id,),
            ).fetchone()
        return self._serialize(updated)
