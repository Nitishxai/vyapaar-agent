import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import httpx
import pytest
from pypdf import PdfReader

from apps.api.payment_api import create_payment_api
from apps.mcp_server.billing.invoice_repository import InvoiceRepository
from apps.mcp_server.billing.invoice_service import (
    InvoiceService,
    InvoiceServiceError,
)
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.inventory.stock_finalization_repository import (
    StockFinalizationRepository,
)
from apps.mcp_server.inventory.stock_finalization_service import (
    StockFinalizationService,
)
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import (
    ConfirmOrderInput,
    CreateOrderDraftInput,
    OrderInput,
    OrderParseOutput,
    ParsedOrderItem,
)
from apps.mcp_server.orders.order_service import OrderService

CREATE_KEY_1 = UUID("50000000-0000-4000-8000-000000000001")
CONFIRM_KEY_1 = UUID("50000000-0000-4000-8000-000000000002")
PAYMENT_KEY_1 = UUID("50000000-0000-4000-8000-000000000003")
CREATE_KEY_2 = UUID("50000000-0000-4000-8000-000000000011")
CONFIRM_KEY_2 = UUID("50000000-0000-4000-8000-000000000012")
PAYMENT_KEY_2 = UUID("50000000-0000-4000-8000-000000000013")


class FixedParser:
    def __init__(self, items: list[ParsedOrderItem]) -> None:
        self._items = items

    def parse(self, _input: OrderInput) -> OrderParseOutput:
        return OrderParseOutput(
            status="parsed",
            items=self._items,
            message="Order parsed.",
        )


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("VYAPAAR_SHOP_NAME", "Sharma Kirana Store")
    monkeypatch.setenv("VYAPAAR_SHOP_DETAILS", "MG Road, Pune | Demo Record")
    db_path = tmp_path / "inventory.sqlite3"
    products = ProductRepository(db_path)
    orders = OrderRepository(products)
    payment_repo = PaymentRepository(orders)
    payment_service = PaymentSimulationService(payment_repo)
    finalization_service = StockFinalizationService(
        StockFinalizationRepository(products)
    )
    invoice_service = InvoiceService(InvoiceRepository(orders))
    return (
        db_path,
        products,
        orders,
        payment_service,
        finalization_service,
        invoice_service,
    )


def _create_finalized_order(
    orders: OrderRepository,
    payments: PaymentSimulationService,
    finalization: StockFinalizationService,
    items: list[ParsedOrderItem],
    *,
    create_key: UUID,
    confirm_key: UUID,
    payment_key: UUID,
    order_text: str = "2 packs tea",
):
    order_service = OrderService(FixedParser(items), orders)
    draft = order_service.create_order_draft(
        CreateOrderDraftInput(order_text=order_text, idempotency_key=create_key)
    )
    assert draft.order is not None
    order_id = draft.order.order_id
    order_service.confirm_order(
        ConfirmOrderInput(
            order_id=order_id,
            confirmation="CONFIRM",
            idempotency_key=confirm_key,
        )
    )
    session = payments.create_session(order_id=order_id, idempotency_key=payment_key)
    assert session.simulation_action_token is not None
    paid = payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )
    finalization.confirm_stock_deduction(order_id=order_id, payment_id=paid.id)
    return order_id, paid


def test_valid_finalized_order_generates_valid_pdf_with_disclaimers_and_db_values(
    tmp_path, monkeypatch
) -> None:
    db_path, products, orders, payments, finalization, invoices = _setup(
        tmp_path, monkeypatch
    )
    products.create(
        ProductCreateInput(name="Assam Tea", sku="TEA-001", unit_price=125.50, unit="pack", stock_quantity=10)
    )
    order_id, paid = _create_finalized_order(
        orders,
        payments,
        finalization,
        [
            ParsedOrderItem(
                product_name="Assam Tea",
                quantity=2,
                product_evidence="Assam Tea",
                quantity_evidence="2",
                unit="pack",
                unit_evidence="packs",
            )
        ],
        create_key=CREATE_KEY_1,
        confirm_key=CONFIRM_KEY_1,
        payment_key=PAYMENT_KEY_1,
    )

    meta = invoices.issue_or_get_invoice(
        order_id=order_id,
        payment_id=paid.id,
        simulated_reference=paid.simulated_reference,
        payment_idempotency_key=PAYMENT_KEY_1,
    )
    assert meta.order_id == order_id
    assert meta.payment_id == paid.id
    assert meta.subtotal_paise == 25100
    assert meta.tax_paise == 0
    assert meta.total_paise == 25100
    assert meta.invoice_access_token is not None

    pdf_bytes, filename = invoices.download_invoice_pdf(
        order_id=order_id, access_token=meta.invoice_access_token
    )
    assert filename == f"{meta.invoice_number}.pdf"
    assert pdf_bytes.startswith(b"%PDF-")

    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) >= 1
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert meta.invoice_number in extracted
    assert "Sharma Kirana Store" in extracted
    assert f"Walk-in Customer (Order #{order_id})" in extracted
    assert "Assam Tea" in extracted
    assert "INR 125.50" in extracted
    assert "INR 251.00" in extracted
    assert "PAID_SIMULATED" in extracted
    assert paid.simulated_reference in extracted.replace("\n", "")
    assert "SIMULATED" in extracted
    assert "NO REAL MONEY TRANSFERRED" in extracted
    assert "NOT A TAX OR GST-COMPLIANT INVOICE" in extracted

    # Second order gets a unique invoice number
    order_id_2, paid_2 = _create_finalized_order(
        orders,
        payments,
        finalization,
        [
            ParsedOrderItem(
                product_name="Assam Tea",
                quantity=1,
                product_evidence="Assam Tea",
                quantity_evidence="1",
                unit="pack",
                unit_evidence="pack",
            )
        ],
        create_key=CREATE_KEY_2,
        confirm_key=CONFIRM_KEY_2,
        payment_key=PAYMENT_KEY_2,
        order_text="1 pack assam tea",
    )
    meta_2 = invoices.issue_or_get_invoice(
        order_id=order_id_2,
        payment_id=paid_2.id,
        simulated_reference=paid_2.simulated_reference,
        payment_idempotency_key=PAYMENT_KEY_2,
    )
    assert meta_2.invoice_number != meta.invoice_number


def test_draft_unpaid_and_failed_orders_cannot_generate_invoice(
    tmp_path, monkeypatch
) -> None:
    _db_path, products, orders, payments, _finalization, invoices = _setup(
        tmp_path, monkeypatch
    )
    products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=50.0, unit="pack", stock_quantity=10)
    )
    order_service = OrderService(
        FixedParser(
            [
                ParsedOrderItem(
                    product_name="Tea",
                    quantity=2,
                    product_evidence="Tea",
                    quantity_evidence="2",
                    unit="pack",
                    unit_evidence="packs",
                )
            ]
        ),
        orders,
    )
    # 1. Draft order
    draft = order_service.create_order_draft(
        CreateOrderDraftInput(order_text="2 packs tea", idempotency_key=CREATE_KEY_1)
    )
    assert draft.order is not None
    draft_id = draft.order.order_id
    with pytest.raises(InvoiceServiceError) as exc_draft:
        invoices.issue_or_get_invoice(
            order_id=draft_id,
            payment_id=1,
            simulated_reference="SIM-00000000000000000000000000000000",
            payment_idempotency_key=PAYMENT_KEY_1,
        )
    assert exc_draft.value.status_code == 404

    # 2. Confirmed (unpaid) order with PENDING payment
    order_service.confirm_order(
        ConfirmOrderInput(
            order_id=draft_id, confirmation="CONFIRM", idempotency_key=CONFIRM_KEY_1
        )
    )
    pending = payments.create_session(order_id=draft_id, idempotency_key=PAYMENT_KEY_1)
    with pytest.raises(InvoiceServiceError) as exc_pending:
        invoices.issue_or_get_invoice(
            order_id=draft_id,
            payment_id=pending.id,
            simulated_reference=pending.simulated_reference,
            payment_idempotency_key=PAYMENT_KEY_1,
        )
    assert exc_pending.value.status_code == 409

    # 3. Failed payment
    assert pending.simulation_action_token is not None
    failed = payments.complete_session(
        payment_id=pending.id,
        action="failure",
        simulation_action_token=pending.simulation_action_token,
    )
    assert failed.status == "PAYMENT_FAILED"
    with pytest.raises(InvoiceServiceError) as exc_failed:
        invoices.issue_or_get_invoice(
            order_id=draft_id,
            payment_id=failed.id,
            simulated_reference=failed.simulated_reference,
            payment_idempotency_key=PAYMENT_KEY_1,
        )
    assert exc_failed.value.status_code == 409


def test_repeated_downloads_do_not_create_duplicate_invoices(
    tmp_path, monkeypatch
) -> None:
    db_path, products, orders, payments, finalization, invoices = _setup(
        tmp_path, monkeypatch
    )
    products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=50.0, unit="pack", stock_quantity=10)
    )
    order_id, paid = _create_finalized_order(
        orders,
        payments,
        finalization,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=2,
                product_evidence="Tea",
                quantity_evidence="2",
                unit="pack",
                unit_evidence="packs",
            )
        ],
        create_key=CREATE_KEY_1,
        confirm_key=CONFIRM_KEY_1,
        payment_key=PAYMENT_KEY_1,
    )
    first = invoices.issue_or_get_invoice(
        order_id=order_id,
        payment_id=paid.id,
        simulated_reference=paid.simulated_reference,
        payment_idempotency_key=PAYMENT_KEY_1,
    )
    second = invoices.issue_or_get_invoice(
        order_id=order_id,
        payment_id=paid.id,
        simulated_reference=paid.simulated_reference,
        payment_idempotency_key=PAYMENT_KEY_1,
    )
    assert first.invoice_id == second.invoice_id
    assert first.invoice_number == second.invoice_number
    assert second.invoice_access_token is not None

    assert first.invoice_access_token is not None
    pdf1, _ = invoices.download_invoice_pdf(
        order_id=order_id, access_token=first.invoice_access_token
    )
    pdf2, _ = invoices.download_invoice_pdf(
        order_id=order_id, access_token=second.invoice_access_token
    )
    assert pdf1.startswith(b"%PDF-")
    assert pdf2.startswith(b"%PDF-")

    with sqlite3.connect(db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM invoices WHERE order_id = ?", (order_id,)
            ).fetchone()[0]
            == 1
        )


def test_pdf_generation_failure_does_not_mutate_business_records(
    tmp_path, monkeypatch
) -> None:
    db_path, products, orders, payments, finalization, invoices = _setup(
        tmp_path, monkeypatch
    )
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=50.0, unit="pack", stock_quantity=10)
    )
    order_id, paid = _create_finalized_order(
        orders,
        payments,
        finalization,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=2,
                product_evidence="Tea",
                quantity_evidence="2",
                unit="pack",
                unit_evidence="packs",
            )
        ],
        create_key=CREATE_KEY_1,
        confirm_key=CONFIRM_KEY_1,
        payment_key=PAYMENT_KEY_1,
    )
    meta = invoices.issue_or_get_invoice(
        order_id=order_id,
        payment_id=paid.id,
        simulated_reference=paid.simulated_reference,
        payment_idempotency_key=PAYMENT_KEY_1,
    )
    assert meta.invoice_access_token is not None

    def fail_render(_record):
        raise RuntimeError("Simulated ReportLab failure")

    monkeypatch.setattr(
        "apps.mcp_server.billing.invoice_service.render_invoice_pdf", fail_render
    )
    with pytest.raises(InvoiceServiceError) as exc:
        invoices.download_invoice_pdf(
            order_id=order_id, access_token=meta.invoice_access_token
        )
    assert exc.value.status_code == 500
    assert exc.value.code == "INVOICE_PDF_GENERATION_FAILED"

    assert products.get(tea.product_id).stock_quantity == 8
    assert orders.get_order(order_id).status == "paid"
    with sqlite3.connect(db_path) as conn:
        assert (
            conn.execute(
                "SELECT status FROM simulated_payments WHERE id = ?", (paid.id,)
            ).fetchone()[0]
            == "PAID_SIMULATED"
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE order_id = ?", (order_id,)
            ).fetchone()[0]
            == 1
        )


@pytest.mark.asyncio
async def test_invoice_http_endpoints_enforce_auth_ownership_and_headers(
    tmp_path, monkeypatch
) -> None:
    _db_path, products, orders, payments, finalization, invoices = _setup(
        tmp_path, monkeypatch
    )
    products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=50.0, unit="pack", stock_quantity=10)
    )
    order_1, paid_1 = _create_finalized_order(
        orders,
        payments,
        finalization,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=2,
                product_evidence="Tea",
                quantity_evidence="2",
                unit="pack",
                unit_evidence="packs",
            )
        ],
        create_key=CREATE_KEY_1,
        confirm_key=CONFIRM_KEY_1,
        payment_key=PAYMENT_KEY_1,
    )
    order_2, paid_2 = _create_finalized_order(
        orders,
        payments,
        finalization,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=1,
                product_evidence="Tea",
                quantity_evidence="1",
                unit="pack",
                unit_evidence="pack",
            )
        ],
        create_key=CREATE_KEY_2,
        confirm_key=CONFIRM_KEY_2,
        payment_key=PAYMENT_KEY_2,
        order_text="1 pack tea",
    )

    api = create_payment_api(payments, invoice_service=invoices)
    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        # Missing invoice before issuance -> 404 (even with token)
        missing_dl = await client.get(
            f"/orders/{order_1}/invoice/download",
            headers={"Authorization": "Bearer some-token"},
        )
        assert missing_dl.status_code == 404
        assert missing_dl.json()["error"]["code"] == "INVOICE_NOT_FOUND"

        # Unauthorized download (no token) -> 401
        no_auth = await client.get(f"/orders/{order_1}/invoice/download")
        assert no_auth.status_code == 401
        assert no_auth.json()["error"]["code"] == "UNAUTHORIZED"

        # Wrong payment/order association on issue -> 403
        mismatch = await client.post(
            f"/orders/{order_1}/invoice",
            json={
                "payment_id": paid_2.id,
                "simulated_reference": paid_2.simulated_reference,
                "payment_idempotency_key": str(PAYMENT_KEY_2),
            },
        )
        assert mismatch.status_code == 403

        # Issue invoice for order 1 and order 2
        # Unauthorized local client without matching payment_idempotency_key -> 403
        unauth_issue = await client.post(
            f"/orders/{order_1}/invoice",
            json={
                "payment_id": paid_1.id,
                "simulated_reference": paid_1.simulated_reference,
                "payment_idempotency_key": "99999999-9999-4999-8999-999999999999",
            },
        )
        assert unauth_issue.status_code == 403
        assert unauth_issue.json()["error"]["code"] == "INVALID_PAYMENT_AUTHORIZATION"

        res1 = await client.post(
            f"/orders/{order_1}/invoice",
            json={
                "payment_id": paid_1.id,
                "simulated_reference": paid_1.simulated_reference,
                "payment_idempotency_key": str(PAYMENT_KEY_1),
            },
        )
        assert res1.status_code == 200
        token_1 = res1.json()["invoice_access_token"]
        inv_num_1 = res1.json()["invoice_number"]

        res2 = await client.post(
            f"/orders/{order_2}/invoice",
            json={
                "payment_id": paid_2.id,
                "simulated_reference": paid_2.simulated_reference,
                "payment_idempotency_key": str(PAYMENT_KEY_2),
            },
        )
        assert res2.status_code == 200
        token_2 = res2.json()["invoice_access_token"]

        # Wrong customer/order token -> 403
        wrong_order = await client.get(
            f"/orders/{order_1}/invoice/download",
            headers={"Authorization": f"Bearer {token_2}"},
        )
        assert wrong_order.status_code == 403
        assert wrong_order.json()["error"]["code"] == "INVALID_INVOICE_TOKEN"

        # Valid download -> 200 PDF with safe headers
        ok_dl = await client.get(
            f"/orders/{order_1}/invoice/download",
            headers={"Authorization": f"Bearer {token_1}"},
        )
        assert ok_dl.status_code == 200
        assert ok_dl.headers["content-type"] == "application/pdf"
        assert (
            ok_dl.headers["content-disposition"]
            == f'attachment; filename="{inv_num_1}.pdf"'
        )
        assert ok_dl.headers["x-content-type-options"] == "nosniff"
        assert ok_dl.content.startswith(b"%PDF-")
def test_expired_invoice_token_is_rejected_and_concurrent_issuance_is_unique(
    tmp_path, monkeypatch
) -> None:
    db_path, products, orders, payments, finalization, invoices = _setup(
        tmp_path, monkeypatch
    )
    products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=50.0, unit="pack", stock_quantity=10)
    )
    order_id, paid = _create_finalized_order(
        orders,
        payments,
        finalization,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=2,
                product_evidence="Tea",
                quantity_evidence="2",
                unit="pack",
                unit_evidence="packs",
            )
        ],
        create_key=CREATE_KEY_1,
        confirm_key=CONFIRM_KEY_1,
        payment_key=PAYMENT_KEY_1,
    )

    def issue_once(_idx: int):
        return invoices.issue_or_get_invoice(
            order_id=order_id,
            payment_id=paid.id,
            simulated_reference=paid.simulated_reference,
            payment_idempotency_key=PAYMENT_KEY_1,
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(issue_once, range(6)))

    assert len({r.invoice_id for r in results}) == 1
    assert len({r.invoice_number for r in results}) == 1
    assert len({r.invoice_access_token for r in results}) == 6

    with sqlite3.connect(db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM invoices WHERE order_id = ?", (order_id,)
            ).fetchone()[0]
            == 1
        )
        conn.execute(
            "UPDATE invoice_access_tokens SET expires_at = '2000-01-01T00:00:00+00:00'"
        )

    with pytest.raises(InvoiceServiceError) as exc:
        invoices.download_invoice_pdf(
            order_id=order_id, access_token=results[0].invoice_access_token
        )
    assert exc.value.status_code == 401
    assert exc.value.code == "INVOICE_TOKEN_EXPIRED"
