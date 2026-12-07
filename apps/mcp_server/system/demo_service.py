import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID, uuid4

from apps.mcp_server.billing.invoice_repository import InvoiceRepository
from apps.mcp_server.billing.invoice_service import InvoiceService
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_schemas import PaymentSessionOutput
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import (
    ProductCreateInput,
    ProductOutput,
    ProductUpdateInput,
)
from apps.mcp_server.inventory.stock_finalization_repository import StockFinalizationRepository
from apps.mcp_server.inventory.stock_finalization_service import StockFinalizationService
from apps.mcp_server.orders.order_repository import OrderRepository, order_request_hash
from apps.mcp_server.orders.order_schemas import QUANTITY_WORDS, ParsedOrderItem
from apps.mcp_server.system.agent_trace_repository import AgentTraceRepository
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.business_summary_service import BusinessSummaryService
from apps.mcp_server.system.dashboard_repository import DashboardRepository
from apps.mcp_server.system.migrations import MAX_SAFE_PAISE, run_migrations
from apps.mcp_server.system.supplier_approval_repository import SupplierApprovalRepository
from apps.mcp_server.system.udhaar_repository import UdhaarRepository

DEMO_SESSION_COOKIE_NAME = "vyapaar_demo_session"
DEMO_CSRF_COOKIE_NAME = "vyapaar_demo_csrf"


class DemoError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class DemoWorkspaceService:
    def __init__(
        self,
        *,
        real_database_path: str | Path,
        demo_database_path: str | Path | None = None,
        session_ttl_seconds: int = 14400,
    ) -> None:
        self.real_database_path = Path(real_database_path).expanduser().resolve()
        env_demo_path = os.environ.get("VYAPAAR_DEMO_DB_PATH", "").strip()
        if demo_database_path is not None:
            resolved_demo = Path(demo_database_path).expanduser().resolve()
        elif env_demo_path:
            resolved_demo = Path(env_demo_path).expanduser().resolve()
        else:
            resolved_demo = self.real_database_path.parent / "demo_workspace.sqlite3"

        if resolved_demo == self.real_database_path:
            raise RuntimeError("Demo database path must never equal the real database path.")

        self.demo_database_path = resolved_demo
        self.session_ttl_seconds = max(60, min(session_ttl_seconds, 86400))
        self._cached_repos = None
        self._init_storage()
        self._seed_if_empty()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.demo_database_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _init_storage(self) -> None:
        self.demo_database_path.parent.mkdir(parents=True, exist_ok=True)
        run_migrations(self.demo_database_path)
        products = ProductRepository(self.demo_database_path)
        orders = OrderRepository(products)
        PaymentRepository(orders)
        StockFinalizationRepository(products)
        InvoiceRepository(orders)
        AuthRepository(products)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS demo_sessions (
                    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_token_hash TEXT NOT NULL UNIQUE,
                    csrf_token_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                )
                """
            )

    def _repos(self) -> tuple[
        ProductRepository,
        OrderRepository,
        PaymentSimulationService,
        StockFinalizationService,
        InvoiceService,
        UdhaarRepository,
        SupplierApprovalRepository,
        DashboardRepository,
        BusinessSummaryService,
        AgentTraceRepository,
    ]:
        if self._cached_repos is None:
            products = ProductRepository(self.demo_database_path)
            orders = OrderRepository(products)
            payments_repo = PaymentRepository(orders)
            payments = PaymentSimulationService(payments_repo)
            payments.demo_mode_active = True
            finalization = StockFinalizationService(StockFinalizationRepository(products))
            invoices = InvoiceService(InvoiceRepository(orders))
            udhaar = UdhaarRepository(products)
            approvals = SupplierApprovalRepository(products)
            dashboard = DashboardRepository(products)
            summary = BusinessSummaryService(products)
            traces = AgentTraceRepository(products)
            self._cached_repos = (products, orders, payments, finalization, invoices, udhaar, approvals, dashboard, summary, traces)
        return self._cached_repos

    def _record_demo_audit(
        self,
        *,
        action: str,
        entity_type: str,
        entity_id: str | int | None,
        after_data: dict[str, object],
    ) -> None:
        now_iso = self._now().isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    actor_type, actor_id, action, entity_type, entity_id,
                    before_json, after_json, request_id, created_at
                )
                VALUES ('demo', 'demo_judge', ?, ?, ?, NULL, ?, ?, ?)
                """,
                (
                    action,
                    entity_type,
                    str(entity_id) if entity_id is not None else None,
                    json.dumps(after_data, separators=(",", ":")),
                    f"demo_{uuid4().hex[:12]}",
                    now_iso,
                ),
            )

    def _record_demo_trace(
        self,
        *,
        operation_name: str,
        step_name: str,
        component: str,
        summary: dict[str, object],
        status: str = "completed",
        duration_ms: int = 12,
        error_code: str | None = None,
        error_summary: str | None = None,
    ) -> str:
        _, _, _, _, _, _, _, _, _, traces = self._repos()
        run_id = f"run_{uuid4().hex}"
        corr_id = f"corr_{uuid4().hex}"
        traces.create_run(
            run_id=run_id,
            correlation_id=corr_id,
            trigger_source="demo_dashboard",
            operation_name=operation_name,
            actor_type="demo",
            actor_id="demo_judge",
            payload={"operation_name": operation_name, "mode": "demo"},
        )
        step, _ = traces.start_step(
            run_id=run_id,
            step_name=step_name,
            component=component,
            summary=summary,
            payload={"step_name": step_name, "component": component},
        )
        traces.complete_step(
            run_id=run_id,
            step_id=int(step["step_id"]),
            status=status,
            duration_ms=duration_ms,
            summary=summary,
            error_code=error_code,
            error_summary=error_summary,
            payload={"status": status, **summary},
        )
        traces.complete_run(
            run_id=run_id,
            status=status,
            duration_ms=duration_ms,
            error_code=error_code,
            error_summary=error_summary,
            payload={"status": status},
        )
        return run_id

    def _seed_if_empty(self) -> None:
        products, orders, payments, finalization, invoices, udhaar, _, _, _, _ = self._repos()
        if products.list_products(include_inactive=True):
            return

        sample_products = [
            ProductCreateInput(name="Basmati Rice 1kg", sku="DEMO-RICE-1KG", unit_price=125.0, unit="kg", stock_quantity=25, low_stock_threshold=5, category="grains", aliases=["chawal", "rice"]),
            ProductCreateInput(name="Toor Dal 1kg", sku="DEMO-DAL-1KG", unit_price=160.0, unit="kg", stock_quantity=18, low_stock_threshold=4, category="pulses", aliases=["arhar dal", "dal"]),
            ProductCreateInput(name="Mustard Oil 1L", sku="DEMO-OIL-1L", unit_price=185.0, unit="litre", stock_quantity=12, low_stock_threshold=3, category="oils", aliases=["sarson tel", "oil"]),
            ProductCreateInput(name="Masala Chai 250g", sku="DEMO-CHAI-250", unit_price=95.0, unit="pack", stock_quantity=3, low_stock_threshold=5, category="beverages", aliases=["chai", "tea"]),
            ProductCreateInput(name="Parle-G Family Pack", sku="DEMO-PARLE-1", unit_price=20.0, unit="pack", stock_quantity=40, low_stock_threshold=10, category="snacks", aliases=["biscuit", "parle g", "parle-g"]),
            ProductCreateInput(name="Maggi 2-Minute Noodles", sku="DEMO-MAGGI-1", unit_price=14.0, unit="pack", stock_quantity=30, low_stock_threshold=5, category="snacks", aliases=["maggi", "noodles"]),
            ProductCreateInput(name="Refined Sugar 1kg", sku="DEMO-SUGAR-1KG", unit_price=48.0, unit="kg", stock_quantity=30, low_stock_threshold=6, category="staples", aliases=["cheeni", "sugar"]),
        ]
        created_products = [products.create(p) for p in sample_products]

        c1 = udhaar.create_customer(name="Asha Kirana Regular", phone="9000011111", credit_limit_paise=200000, notes="Sample Udhaar customer", actor_id="demo_seed")
        udhaar.create_customer(name="Vikram Tea Stall", phone="9000022222", credit_limit_paise=500000, notes="Sample wholesale buyer", actor_id="demo_seed")
        udhaar.record_credit_entry(
            customer_id=int(c1["customer_id"]),
            amount_paise=25000,
            due_date="2026-12-01",
            order_id=None,
            idempotency_key=f"demo-seed-udhaar-{uuid4().hex}",
            approved_by="demo_seed",
            notes="Sample Udhaar entry",
        )

        rice = created_products[0]
        draft = orders.create_order_draft(
            [ParsedOrderItem(product_name=rice.name, quantity=2, product_evidence=rice.name, quantity_evidence="2", unit="kg", unit_evidence="kg")],
            uuid4(),
            order_request_hash(f"demo-seed-{rice.name}"),
        )
        if draft.order is not None:
            orders.confirm_order(draft.order.order_id, uuid4())
            pay_key = uuid4()
            pay = payments.create_session(order_id=draft.order.order_id, idempotency_key=pay_key, actor_type="system", actor_id="demo_seed")
            if pay.simulation_action_token:
                paid = payments.complete_session(
                    payment_id=pay.id,
                    action="success",
                    simulation_action_token=pay.simulation_action_token,
                    actor_type="system",
                    actor_id="demo_seed",
                )
                finalization.confirm_stock_deduction(
                    order_id=draft.order.order_id,
                    payment_id=paid.id,
                    actor_type="system",
                    actor_id="demo_seed",
                )
                invoices.issue_or_get_invoice(
                    order_id=draft.order.order_id,
                    payment_id=paid.id,
                    simulated_reference=paid.simulated_reference,
                    payment_idempotency_key=pay_key,
                    actor_type="system",
                    actor_id="demo_seed",
                )
                self._record_demo_trace(
                    operation_name="demo.seed_sample_order",
                    step_name="finalize_sample_order",
                    component="demo_seed",
                    summary={"order_id": draft.order.order_id, "total_paise": draft.order.total_paise},
                )

    def enter_demo(self) -> dict[str, object]:
        now = self._now()
        expires_at = now + timedelta(seconds=self.session_ttl_seconds)
        session_token = token_urlsafe(32)
        csrf_token = token_urlsafe(32)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO demo_sessions (session_token_hash, csrf_token_hash, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    self._token_hash(session_token),
                    self._token_hash(csrf_token),
                    now.isoformat(),
                    expires_at.isoformat(),
                ),
            )
        return {
            "authenticated": True,
            "mode": "demo",
            "banner": "DEMO WORKSPACE — SAMPLE DATA",
            "expires_at": expires_at.isoformat(),
            "session_token": session_token,
            "csrf_token": csrf_token,
        }

    def verify_session(self, session_token: str | None) -> dict[str, object]:
        if not session_token or not session_token.strip():
            raise DemoError("DEMO_UNAUTHENTICATED", "Demo session is required.", 401)
        token_hash = self._token_hash(session_token.strip())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM demo_sessions WHERE session_token_hash = ?",
                (token_hash,),
            ).fetchone()
        if row is None:
            raise DemoError("DEMO_UNAUTHENTICATED", "Invalid demo session.", 401)
        if row["revoked_at"] is not None:
            raise DemoError("DEMO_SESSION_REVOKED", "Demo session has been revoked.", 401)
        if datetime.fromisoformat(str(row["expires_at"])) <= self._now():
            raise DemoError("DEMO_SESSION_EXPIRED", "Demo session has expired.", 401)
        return dict(row)

    def verify_csrf(self, session: dict[str, object], csrf_token: str | None) -> None:
        if not csrf_token or not csrf_token.strip():
            raise DemoError("DEMO_CSRF_INVALID", "Missing demo CSRF token.", 403)
        if not hmac.compare_digest(str(session["csrf_token_hash"]), self._token_hash(csrf_token.strip())):
            raise DemoError("DEMO_CSRF_INVALID", "Invalid demo CSRF token.", 403)

    def exit_demo(self, session_token: str | None, csrf_token: str | None) -> None:
        session = self.verify_session(session_token)
        self.verify_csrf(session, csrf_token)
        with self._connect() as conn:
            conn.execute(
                "UPDATE demo_sessions SET revoked_at = ? WHERE session_id = ?",
                (self._now().isoformat(), int(session["session_id"])),
            )

    def reset_workspace(self) -> dict[str, object]:
        with self._connect() as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            for table in (
                "udhaar_ledger_entries",
                "udhaar_customers",
                "supplier_reorders",
                "stream_events",
                "agent_steps",
                "agent_runs",
                "invoice_access_tokens",
                "invoices",
                "stock_movements",
                "simulated_payment_action_tokens",
                "simulated_payments",
                "stock_reservations",
                "order_items",
                "orders",
                "products",
                "audit_logs",
            ):
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if exists:
                    conn.execute(f'DELETE FROM "{table}"')
            conn.execute("PRAGMA foreign_keys = ON")
        self._seed_if_empty()
        self._record_demo_audit(action="demo.workspace_reset", entity_type="demo_workspace", entity_id="demo", after_data={"reset": True})
        return {"reset": True, "banner": "DEMO WORKSPACE — SAMPLE DATA"}

    def list_products(self) -> list[ProductOutput]:
        products, *_ = self._repos()
        return products.list_products(include_inactive=False)

    def create_product(self, payload: ProductCreateInput) -> ProductOutput:
        products, *_ = self._repos()
        t0 = time.monotonic()
        try:
            created = products.create(payload)
        except ValueError as err:
            self._record_demo_trace(
                operation_name="demo.create_product",
                step_name="persist_demo_product",
                component="demo_inventory",
                summary={"sku": payload.sku},
                status="failed",
                duration_ms=int((time.monotonic() - t0) * 1000),
                error_code="DEMO_PRODUCT_ERROR",
                error_summary=str(err)[:160],
            )
            raise DemoError("DEMO_PRODUCT_ERROR", str(err), 400) from err
        self._record_demo_audit(
            action="demo.product_created",
            entity_type="product",
            entity_id=created.product_id,
            after_data={"name": created.name, "sku": created.sku, "stock_quantity": created.stock_quantity, "price_paise": created.price_paise},
        )
        self._record_demo_trace(
            operation_name="demo.create_product",
            step_name="persist_demo_product",
            component="demo_inventory",
            summary={"product_id": created.product_id, "sku": created.sku},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return created

    def update_product(self, product_id: int, payload: ProductUpdateInput) -> ProductOutput:
        products, *_ = self._repos()
        t0 = time.monotonic()
        try:
            updated = products.update(payload)
        except ValueError as err:
            raise DemoError("DEMO_PRODUCT_ERROR", str(err), 400) from err
        if updated is None:
            raise DemoError("DEMO_PRODUCT_NOT_FOUND", "Demo product not found.", 404)
        self._record_demo_audit(
            action="demo.product_updated",
            entity_type="product",
            entity_id=updated.product_id,
            after_data={"name": updated.name, "stock_quantity": updated.stock_quantity, "price_paise": updated.price_paise},
        )
        self._record_demo_trace(
            operation_name="demo.update_product",
            step_name="update_demo_product",
            component="demo_inventory",
            summary={"product_id": updated.product_id, "stock_quantity": updated.stock_quantity},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return updated

    def delete_product(self, product_id: int) -> dict[str, object]:
        products, *_ = self._repos()
        try:
            found, deactivated = products.delete_or_deactivate(product_id)
        except ValueError as err:
            raise DemoError("DEMO_PRODUCT_ERROR", str(err), 409) from err
        if not found:
            raise DemoError("DEMO_PRODUCT_NOT_FOUND", "Demo product not found.", 404)
        self._record_demo_audit(
            action="demo.product_deleted",
            entity_type="product",
            entity_id=product_id,
            after_data={"deleted": True, "deactivated": deactivated},
        )
        return {"deleted": True, "product_id": product_id, "deactivated": deactivated}

    def list_customers(self, *, overdue_only: bool = False) -> list[dict[str, object]]:
        _, _, _, _, _, udhaar, *_ = self._repos()
        return udhaar.list_customers(overdue_only=overdue_only)

    def create_customer(self, *, name: str, phone: str, credit_limit_paise: int, notes: str = "") -> dict[str, object]:
        _, _, _, _, _, udhaar, *_ = self._repos()
        created = udhaar.create_customer(name=name, phone=phone, credit_limit_paise=credit_limit_paise, notes=notes, actor_id="demo_judge")
        self._record_demo_trace(
            operation_name="demo.create_customer",
            step_name="persist_demo_customer",
            component="demo_customers",
            summary={"customer_id": created["customer_id"]},
        )
        return created

    def update_customer(
        self,
        *,
        customer_id: int,
        name: str | None = None,
        phone: str | None = None,
        credit_limit_paise: int | None = None,
        notes: str | None = None,
    ) -> dict[str, object]:
        now_iso = self._now().isoformat()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM udhaar_customers WHERE customer_id = ?", (customer_id,)).fetchone()
            if row is None:
                raise DemoError("DEMO_CUSTOMER_NOT_FOUND", "Demo customer not found.", 404)
            new_name = name.strip()[:120] if name is not None and name.strip() else str(row["name"])
            new_phone = phone.strip()[:32] if phone is not None else str(row["phone"])
            new_limit = credit_limit_paise if credit_limit_paise is not None else int(row["credit_limit_paise"])
            if new_limit < 0 or new_limit > MAX_SAFE_PAISE:
                raise DemoError("INVALID_LIMIT", "Credit limit out of range.", 400)
            new_notes = notes.strip()[:300] if notes is not None else str(row["notes"])
            conn.execute(
                """
                UPDATE udhaar_customers
                SET name = ?, phone = ?, credit_limit_paise = ?, notes = ?, updated_at = ?
                WHERE customer_id = ?
                """,
                (new_name, new_phone, new_limit, new_notes, now_iso, customer_id),
            )
        self._record_demo_audit(
            action="demo.customer_updated",
            entity_type="udhaar_customer",
            entity_id=customer_id,
            after_data={"name": new_name, "credit_limit_paise": new_limit},
        )
        customers = self.list_customers()
        return next(c for c in customers if c["customer_id"] == customer_id)

    def list_orders(self) -> list[dict[str, object]]:
        with self._connect() as conn:
            order_rows = conn.execute(
                "SELECT order_id, status, total_paise, created_at, updated_at FROM orders ORDER BY order_id DESC LIMIT 100"
            ).fetchall()
            results: list[dict[str, object]] = []
            for row in order_rows:
                oid = int(row["order_id"])
                items = conn.execute(
                    "SELECT product_id, product_name_snapshot AS product_name, unit_snapshot AS unit, quantity, unit_price_paise, line_total_paise FROM order_items WHERE order_id = ?",
                    (oid,),
                ).fetchall()
                pay = conn.execute(
                    "SELECT id AS payment_id, status, amount_paise, simulated_reference FROM simulated_payments WHERE order_id = ? ORDER BY id DESC LIMIT 1",
                    (oid,),
                ).fetchone()
                inv = conn.execute(
                    "SELECT invoice_id, invoice_number, created_at FROM invoices WHERE order_id = ?",
                    (oid,),
                ).fetchone()
                results.append(
                    {
                        "order_id": oid,
                        "status": str(row["status"]),
                        "total_paise": int(row["total_paise"]),
                        "customer_label": "Demo Customer",
                        "created_at": str(row["created_at"]),
                        "updated_at": str(row["updated_at"]),
                        "items": [dict(i) for i in items],
                        "payment": dict(pay) if pay is not None else None,
                        "invoice": dict(inv) if inv is not None else None,
                    }
                )
        return results

    def create_and_confirm_order(
        self,
        *,
        items: list[dict[str, int]],
        idempotency_key: str | None = None,
        confirm: bool = True,
    ) -> dict[str, object]:
        if not items:
            raise DemoError("DEMO_EMPTY_ORDER", "Select at least one product and quantity.", 400)
        products, orders, *_ = self._repos()
        parsed_items: list[ParsedOrderItem] = []
        for entry in items:
            pid = int(entry["product_id"])
            qty = int(entry["quantity"])
            if qty <= 0:
                raise DemoError("DEMO_INVALID_QTY", "Quantity must be positive.", 400)
            prod = products.get(pid)
            if prod is None or not prod.is_active:
                raise DemoError("DEMO_PRODUCT_NOT_FOUND", f"Demo product {pid} not found.", 404)
            parsed_items.append(
                ParsedOrderItem(
                    product_name=prod.name,
                    quantity=qty,
                    product_evidence=prod.name,
                    quantity_evidence=str(qty),
                    unit=prod.unit if prod.unit in {"kg", "g", "litre", "ml", "piece", "pack"} else None,
                    unit_evidence=prod.unit if prod.unit in {"kg", "g", "litre", "ml", "piece", "pack"} else None,
                )
            )
        try:
            key = UUID(idempotency_key) if idempotency_key else uuid4()
        except ValueError:
            key = uuid4()
        req_hash = order_request_hash(json.dumps(items, sort_keys=True))
        existing = orders.find_created_order(key, req_hash)
        if existing is not None and existing.order is not None:
            return existing.order.model_dump(mode="json")

        t0 = time.monotonic()
        draft = orders.create_order_draft(parsed_items, key, req_hash)
        if draft.status != "draft" or draft.order is None:
            raise DemoError("DEMO_ORDER_FAILED", draft.message, 409)
        result_order = draft.order
        if confirm:
            try:
                confirmed = orders.confirm_order(draft.order.order_id, uuid4())
                result_order = confirmed.order
            except ValueError as err:
                raise DemoError("DEMO_INSUFFICIENT_STOCK", str(err), 409) from err

        self._record_demo_audit(
            action="demo.order_created",
            entity_type="order",
            entity_id=result_order.order_id,
            after_data={"status": result_order.status, "total_paise": result_order.total_paise},
        )
        self._record_demo_trace(
            operation_name="demo.create_order",
            step_name="confirm_demo_order" if confirm else "create_demo_draft",
            component="demo_orders",
            summary={"order_id": result_order.order_id, "total_paise": result_order.total_paise},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return result_order.model_dump(mode="json")

    def cancel_order(self, *, order_id: int) -> dict[str, object]:
        _, orders, *_ = self._repos()
        try:
            res = orders.release_order_reservation(order_id, uuid4())
        except ValueError as err:
            raise DemoError("DEMO_CANCEL_FAILED", str(err), 409) from err
        self._record_demo_audit(
            action="demo.order_cancelled",
            entity_type="order",
            entity_id=order_id,
            after_data={"status": res.order.status},
        )
        return res.order.model_dump(mode="json")

    def list_billing(self) -> list[dict[str, object]]:
        _, _, _, _, _, _, _, dashboard, _, _ = self._repos()
        return list(dashboard.list_billing()["payments"])  # type: ignore[return-value]

    def create_simulated_payment(self, *, order_id: int) -> PaymentSessionOutput:
        _, _, payments, *_ = self._repos()
        res = payments.create_session(
            order_id=order_id,
            idempotency_key=uuid4(),
            actor_type="system",
            actor_id="demo_judge",
        )
        self._record_demo_audit(
            action="demo.payment_created",
            entity_type="simulated_payment",
            entity_id=res.id,
            after_data={"order_id": order_id, "amount_paise": res.amount_paise, "status": res.status},
        )
        return res

    def complete_simulated_payment(
        self, *, payment_id: int, order_id: int, action: str, simulation_action_token: str
    ) -> dict[str, object]:
        _, _, payments, finalization, invoices, *_ = self._repos()
        t0 = time.monotonic()
        result = payments.complete_session(
            payment_id=payment_id,
            expected_order_id=order_id,
            action=action,  # type: ignore[arg-type]
            simulation_action_token=simulation_action_token,
            actor_type="system",
            actor_id="demo_judge",
        )
        invoice_meta = None
        if result.status == "PAID_SIMULATED":
            finalization.confirm_stock_deduction(
                order_id=order_id,
                payment_id=result.id,
                actor_type="system",
                actor_id="demo_judge",
            )
            with self._connect() as conn:
                pay_row = conn.execute(
                    "SELECT idempotency_key FROM simulated_payments WHERE id = ?",
                    (result.id,),
                ).fetchone()
            pay_key = UUID(str(pay_row["idempotency_key"])) if pay_row else uuid4()
            invoice_meta = invoices.issue_or_get_invoice(
                order_id=order_id,
                payment_id=result.id,
                simulated_reference=result.simulated_reference,
                payment_idempotency_key=pay_key,
                actor_type="system",
                actor_id="demo_judge",
            ).model_dump(mode="json")
        self._record_demo_audit(
            action="demo.payment_simulated",
            entity_type="simulated_payment",
            entity_id=result.id,
            after_data={"order_id": order_id, "status": result.status, "amount_paise": result.amount_paise},
        )
        self._record_demo_trace(
            operation_name="demo.simulate_payment",
            step_name="complete_demo_payment",
            component="demo_billing",
            summary={"payment_id": result.id, "order_id": order_id, "status": result.status},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        out = result.model_dump(mode="json")
        out["simulation_label"] = "SIMULATED DEMO PAYMENT — NO REAL MONEY"
        out["invoice"] = invoice_meta
        return out

    def download_invoice_pdf(self, *, order_id: int) -> tuple[bytes, str]:
        _, _, _, _, invoices, *_ = self._repos()
        with self._connect() as conn:
            pay_row = conn.execute(
                "SELECT id, simulated_reference, idempotency_key FROM simulated_payments WHERE order_id = ? AND status = 'PAID_SIMULATED' ORDER BY id DESC LIMIT 1",
                (order_id,),
            ).fetchone()
        if pay_row is None:
            raise DemoError("DEMO_INVOICE_NOT_ELIGIBLE", "Invoice requires a PAID_SIMULATED order.", 409)
        meta = invoices.issue_or_get_invoice(
            order_id=order_id,
            payment_id=int(pay_row["id"]),
            simulated_reference=str(pay_row["simulated_reference"]),
            payment_idempotency_key=UUID(str(pay_row["idempotency_key"])),
            actor_type="system",
            actor_id="demo_judge",
        )
        return invoices.download_invoice_pdf(
            order_id=order_id,
            access_token=meta.invoice_access_token,
            actor_type="system",
            actor_id="demo_judge",
        )

    def list_ledger(self, *, customer_id: int | None = None) -> list[dict[str, object]]:
        _, _, _, _, _, udhaar, *_ = self._repos()
        return udhaar.list_ledger_entries(customer_id=customer_id, limit=150)

    def record_credit(
        self,
        *,
        customer_id: int,
        amount_paise: int,
        due_date: str | None,
        order_id: int | None,
        idempotency_key: str,
        notes: str = "",
    ) -> dict[str, object]:
        _, _, _, _, _, udhaar, *_ = self._repos()
        entry = udhaar.record_credit_entry(
            customer_id=customer_id,
            amount_paise=amount_paise,
            due_date=due_date,
            order_id=order_id,
            idempotency_key=idempotency_key,
            approved_by="demo_judge",
            notes=notes,
        )
        self._record_demo_trace(
            operation_name="demo.udhaar_credit",
            step_name="record_demo_credit",
            component="demo_ledger",
            summary={"customer_id": customer_id, "amount_paise": amount_paise},
        )
        return entry

    def record_repayment(
        self,
        *,
        customer_id: int,
        amount_paise: int,
        repayment_method: str,
        order_id: int | None,
        idempotency_key: str,
        notes: str = "",
    ) -> dict[str, object]:
        _, _, _, _, _, udhaar, *_ = self._repos()
        entry = udhaar.record_repayment(
            customer_id=customer_id,
            amount_paise=amount_paise,
            repayment_method=repayment_method,
            order_id=order_id,
            idempotency_key=idempotency_key,
            approved_by="demo_judge",
            notes=notes,
        )
        self._record_demo_trace(
            operation_name="demo.udhaar_repayment",
            step_name="record_demo_repayment",
            component="demo_ledger",
            summary={"customer_id": customer_id, "amount_paise": amount_paise},
        )
        return entry

    def list_approvals(self) -> dict[str, object]:
        _, _, _, _, _, _, approvals, *_ = self._repos()
        return {
            "recommendations": approvals.list_recommendations(),
            "reorders": approvals.list_reorders(),
        }

    def create_approval_draft(
        self,
        *,
        product_id: int,
        supplier_name: str,
        recommended_qty: int,
        estimated_unit_cost_paise: int,
        idempotency_key: str,
        notes: str = "",
    ) -> dict[str, object]:
        _, _, _, _, _, _, approvals, *_ = self._repos()
        draft = approvals.create_draft(
            product_id=product_id,
            supplier_name=supplier_name,
            recommended_qty=recommended_qty,
            estimated_unit_cost_paise=estimated_unit_cost_paise,
            idempotency_key=idempotency_key,
            actor_id="demo_judge",
            notes=notes,
        )
        self._record_demo_trace(
            operation_name="demo.create_reorder_draft",
            step_name="persist_reorder_draft",
            component="demo_approvals",
            summary={"reorder_id": draft["reorder_id"], "product_id": product_id},
        )
        return draft

    def decide_approval(self, *, reorder_id: int, decision: str, decision_note: str = "") -> dict[str, object]:
        _, _, _, _, _, _, approvals, *_ = self._repos()
        res = approvals.decide_reorder(
            reorder_id=reorder_id,
            decision=decision,  # type: ignore[arg-type]
            decided_by="demo_judge",
            decision_note=decision_note,
        )
        self._record_demo_trace(
            operation_name="demo.decide_reorder",
            step_name="record_approval_decision",
            component="demo_approvals",
            summary={"reorder_id": reorder_id, "decision": decision},
        )
        return res

    def list_agent_runs(self) -> list[dict[str, object]]:
        *_, traces = self._repos()
        return traces.list_runs(limit=50)

    def get_agent_run(self, run_id: str) -> dict[str, object]:
        *_, traces = self._repos()
        run = traces.get_run(run_id)
        if run is None:
            raise DemoError("DEMO_RUN_NOT_FOUND", "Demo agent run not found.", 404)
        return run

    def list_audit_events(self) -> list[dict[str, object]]:
        _, _, _, _, _, _, _, dashboard, *_ = self._repos()
        return list(dashboard.list_audit_events(limit=100)["events"])  # type: ignore[return-value]

    def parse_and_draft_chat(self, *, order_text: str, idempotency_key: str | None = None) -> dict[str, object]:
        clean = order_text.strip()
        if not clean:
            return {"status": "needs_clarification", "order": None, "message": "Please type an order in Hindi, Hinglish, or English (e.g., '2 kg Basmati Rice')."}

        products = self.list_products()
        lowered = clean.casefold()
        matched_items: list[dict[str, int]] = []
        for prod in products:
            candidates = [prod.name.casefold(), *(a.casefold() for a in prod.aliases)]
            short_name = re.sub(r"\s+\d+(?:kg|g|l|ml|gm)\b", "", prod.name.casefold()).strip()
            if short_name:
                candidates.append(short_name)
            matched_term = next((c for c in candidates if c and c in lowered), None)
            if not matched_term:
                continue
            idx = lowered.find(matched_term)
            prefix = lowered[max(0, idx - 32):idx]
            qty = 1
            tokens = re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", prefix)
            for tok in reversed(tokens):
                if tok.isdigit():
                    qty = max(1, int(tok))
                    break
                if tok in QUANTITY_WORDS and QUANTITY_WORDS[tok] > 0:
                    qty = QUANTITY_WORDS[tok]
                    break
            matched_items.append({"product_id": prod.product_id, "quantity": qty})

        if not matched_items:
            self._record_demo_trace(
                operation_name="demo.chat_order_parse",
                step_name="parse_demo_chat",
                component="demo_chat",
                summary={"status": "needs_clarification"},
            )
            return {
                "status": "needs_clarification",
                "order": None,
                "message": "Could not match a demo catalogue product. Try e.g. '2 kg Basmati Rice' or '3 pack Masala Chai'.",
            }

        draft = self.create_and_confirm_order(
            items=matched_items,
            idempotency_key=idempotency_key,
            confirm=False,
        )
        return {"status": "draft", "order": draft, "message": "Demo draft created from demo catalogue."}

    def confirm_chat_order(self, *, order_id: int) -> dict[str, object]:
        _, orders, *_ = self._repos()
        try:
            res = orders.confirm_order(order_id, uuid4())
        except ValueError as err:
            raise DemoError("DEMO_CONFIRM_FAILED", str(err), 409) from err
        self._record_demo_audit(
            action="demo.chat_order_confirmed",
            entity_type="order",
            entity_id=order_id,
            after_data={"status": res.order.status, "total_paise": res.order.total_paise},
        )
        return res.order.model_dump(mode="json")

    def get_summary(self) -> dict[str, object]:
        _, _, _, _, _, _, _, dashboard, summary, _ = self._repos()
        dash_sum = dashboard.get_summary()
        bi_sum = summary.get_business_summary()
        return {
            **dash_sum,
            "business_summary": bi_sum,
            "mode": "demo",
            "banner": "DEMO WORKSPACE — SAMPLE DATA",
        }
