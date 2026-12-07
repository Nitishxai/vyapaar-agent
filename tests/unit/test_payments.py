import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import UUID

import httpx
import pytest

from apps.api.payment_api import create_payment_api
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import (
    PaymentDatabaseError,
    PaymentSimulationError,
    PaymentSimulationService,
)
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.orders.order_repository import OrderRepository, OrderStateError
from apps.mcp_server.orders.order_schemas import (
    ConfirmOrderInput,
    CreateOrderDraftInput,
    OrderInput,
    OrderParseOutput,
    ParsedOrderItem,
    ReleaseOrderReservationInput,
)
from apps.mcp_server.orders.order_service import OrderService

CREATE_KEY = UUID("00000000-0000-4000-8000-000000000101")
CONFIRM_KEY = UUID("00000000-0000-4000-8000-000000000102")
PAYMENT_KEY = UUID("00000000-0000-4000-8000-000000000103")


class FixedOrderParser:
    def parse(self, _input: OrderInput) -> OrderParseOutput:
        return OrderParseOutput(
            status="parsed",
            items=[
                ParsedOrderItem(
                    product_name="Tea",
                    quantity=2,
                    product_evidence="Tea",
                    quantity_evidence="2",
                    unit="pack",
                    unit_evidence="pack",
                )
            ],
            message="Order parsed.",
        )


def prepare_payment(
    tmp_path, monkeypatch, *, demo_mode: bool = True
) -> tuple[
    PaymentSimulationService,
    ProductRepository,
    OrderRepository,
    int,
    int,
]:
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true" if demo_mode else "false")
    monkeypatch.setenv("VYAPAAR_PAYMENT_TTL_SECONDS", "300")
    products = ProductRepository(tmp_path / "inventory.sqlite3")
    orders = OrderRepository(products)
    product = products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=2.5, unit="pack",
            stock_quantity=5,
        )
    )
    order_service = OrderService(FixedOrderParser(), orders)
    draft = order_service.create_order_draft(
        CreateOrderDraftInput(
            order_text="2 packs tea",
            idempotency_key=CREATE_KEY,
        )
    )
    assert draft.order is not None
    order_id = draft.order.order_id
    order_service.confirm_order(
        ConfirmOrderInput(
            order_id=order_id,
            confirmation="CONFIRM",
            idempotency_key=CONFIRM_KEY,
        )
    )
    payment_service = PaymentSimulationService(PaymentRepository(orders))
    return payment_service, products, orders, product.product_id, order_id


def create_session(
    service: PaymentSimulationService,
    order_id: int,
    *,
    request_id: str = "req-payment-test",
):
    return service.create_session(
        order_id=order_id,
        idempotency_key=PAYMENT_KEY,
        request_id=request_id,
    )


def test_success_simulation_uses_database_amount_and_never_deducts_stock(
    tmp_path, monkeypatch
) -> None:
    payments, products, orders, product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    session = create_session(payments, order_id)

    assert session.status == "PENDING"
    assert session.amount_paise == 500
    assert session.simulation_action_token is not None
    token = session.simulation_action_token
    with sqlite3.connect(products.database_path) as connection:
        token_hash = connection.execute(
            """
            SELECT token_hash FROM simulated_payment_action_tokens
            WHERE payment_id = ?
            """,
            (session.id,),
        ).fetchone()[0]
    result = payments.complete_session(
        payment_id=session.id,
        expected_order_id=order_id,
        action="success",
        simulation_action_token=token,
        request_id="req-success",
    )

    assert result.status == "PAID_SIMULATED"
    assert result.simulation_action_token is None
    assert products.get(product_id).stock_quantity == 5
    assert orders.get_order(order_id).status == "confirmed"
    assert orders.reservations_for_order(order_id) == [(product_id, 2)]

    with sqlite3.connect(products.database_path) as connection:
        row = connection.execute(
            """
            SELECT actor_type, actor_id, action, entity_id, after_json,
                   request_id, created_at
            FROM audit_logs
            WHERE action = 'payment.success_simulated'
            """
        ).fetchone()
        remaining_token_count = connection.execute(
            "SELECT COUNT(*) FROM simulated_payment_action_tokens WHERE payment_id = ?",
            (session.id,),
        ).fetchone()[0]
    audit_result = json.loads(row[4])
    assert row[0] == "customer_web"
    assert row[1] == "web"
    assert row[2] == "payment.success_simulated"
    assert row[3] == str(session.id)
    assert row[5] == "req-success"
    assert datetime.fromisoformat(row[6]).tzinfo is not None
    assert audit_result["order_id"] == order_id
    assert audit_result["result"] == "PAID_SIMULATED"
    assert token not in json.dumps(audit_result)
    assert token_hash != token
    assert len(token_hash) == 64
    assert remaining_token_count == 0


def test_failed_simulation_preserves_reservation_without_stock_deduction(
    tmp_path, monkeypatch
) -> None:
    payments, products, orders, product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    session = create_session(payments, order_id)
    assert session.simulation_action_token is not None

    failed = payments.complete_session(
        payment_id=session.id,
        expected_order_id=order_id,
        action="failure",
        simulation_action_token=session.simulation_action_token,
    )

    assert failed.status == "PAYMENT_FAILED"
    assert products.get(product_id).stock_quantity == 5
    assert orders.get_order(order_id).status == "confirmed"
    assert orders.reservations_for_order(order_id) == [(product_id, 2)]
    with sqlite3.connect(products.database_path) as connection:
        event = connection.execute(
            "SELECT action, after_json FROM audit_logs "
            "WHERE action = 'payment.failure_simulated'"
        ).fetchone()
    assert event[0] == "payment.failure_simulated"
    assert json.loads(event[1])["order_id"] == order_id


def test_duplicate_create_is_idempotent_and_rotates_the_retry_token(
    tmp_path, monkeypatch
) -> None:
    payments, products, _orders, _product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    first = create_session(payments, order_id)
    second = create_session(payments, order_id, request_id="req-retry")

    assert second.id == first.id
    assert second.simulated_reference == first.simulated_reference
    assert second.simulation_action_token != first.simulation_action_token
    with sqlite3.connect(products.database_path) as connection:
        payment_count = connection.execute(
            "SELECT COUNT(*) FROM simulated_payments WHERE order_id = ?",
            (order_id,),
        ).fetchone()[0]
        token_count = connection.execute(
            "SELECT COUNT(*) FROM simulated_payment_action_tokens WHERE payment_id = ?",
            (first.id,),
        ).fetchone()[0]
    assert payment_count == 1
    assert token_count == 1

    assert second.simulation_action_token is not None
    assert first.simulation_action_token is not None
    with pytest.raises(PaymentSimulationError) as stale_token:
        payments.complete_session(
            payment_id=second.id,
            action="success",
            simulation_action_token=first.simulation_action_token,
        )
    assert stale_token.value.code == "INVALID_SIMULATION_TOKEN"

    result = payments.complete_session(
        payment_id=second.id,
        action="failure",
        simulation_action_token=second.simulation_action_token,
    )
    assert result.status == "PAYMENT_FAILED"


def test_expired_session_is_finalized_and_audited(tmp_path, monkeypatch) -> None:
    payments, products, _orders, _product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    session = create_session(payments, order_id)
    with sqlite3.connect(products.database_path) as connection:
        connection.execute(
            "UPDATE simulated_payments SET expires_at = '2000-01-01T00:00:00+00:00' "
            "WHERE id = ?",
            (session.id,),
        )

    expired = payments.get_session(session.id, request_id="req-expiry")

    assert expired.status == "EXPIRED"
    assert expired.decided_at == "2000-01-01T00:00:00+00:00"
    with sqlite3.connect(products.database_path) as connection:
        event = connection.execute(
            "SELECT action, request_id, after_json FROM audit_logs "
            "WHERE action = 'payment.expired'"
        ).fetchone()
    assert event[0] == "payment.expired"
    assert event[1] == "req-expiry"
    assert json.loads(event[2])["order_id"] == order_id


def test_invalid_token_and_wrong_order_are_rejected_and_audited(
    tmp_path, monkeypatch
) -> None:
    payments, products, _orders, _product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    session = create_session(payments, order_id)
    assert session.simulation_action_token is not None

    with pytest.raises(PaymentSimulationError) as wrong_order:
        payments.complete_session(
            payment_id=session.id,
            expected_order_id=order_id + 1,
            action="success",
            simulation_action_token=session.simulation_action_token,
        )
    assert wrong_order.value.code == "PAYMENT_ORDER_MISMATCH"

    with pytest.raises(PaymentSimulationError) as invalid_token:
        payments.complete_session(
            payment_id=session.id,
            expected_order_id=order_id,
            action="success",
            simulation_action_token="x" * 48,
        )
    assert invalid_token.value.code == "INVALID_SIMULATION_TOKEN"

    with sqlite3.connect(products.database_path) as connection:
        rejected = connection.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action = 'payment.action_rejected'"
        ).fetchone()[0]
    assert rejected == 2


def test_demo_mode_off_rejects_success_and_records_rejection(
    tmp_path, monkeypatch
) -> None:
    payments, products, _orders, _product_id, order_id = prepare_payment(
        tmp_path, monkeypatch, demo_mode=False
    )
    session = create_session(payments, order_id)

    assert session.status == "PENDING"
    assert session.demo_mode_active is False
    assert session.simulation_action_token is None
    with pytest.raises(PaymentSimulationError) as error:
        payments.complete_session(
            payment_id=session.id,
            action="success",
            simulation_action_token="x" * 48,
        )
    assert error.value.code == "DEMO_MODE_DISABLED"
    with sqlite3.connect(products.database_path) as connection:
        row = connection.execute(
            "SELECT status FROM simulated_payments WHERE id = ?", (session.id,)
        ).fetchone()
        audit = connection.execute(
            "SELECT after_json FROM audit_logs "
            "WHERE action = 'payment.action_rejected'"
        ).fetchone()
    assert row[0] == "PENDING"
    assert "DEMO_MODE_DISABLED" in audit[0]


def test_duplicate_concurrent_finalization_has_one_winner(
    tmp_path, monkeypatch
) -> None:
    payments, products, _orders, product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    session = create_session(payments, order_id)
    assert session.simulation_action_token is not None

    def complete():
        try:
            return payments.complete_session(
                payment_id=session.id,
                action="success",
                simulation_action_token=session.simulation_action_token,
            )
        except PaymentSimulationError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: complete(), range(2)))

    assert sum(getattr(result, "status", None) == "PAID_SIMULATED" for result in results) == 1
    assert sum(isinstance(result, PaymentSimulationError) for result in results) == 1
    assert products.get(product_id).stock_quantity == 5


def test_failed_audit_write_rolls_back_payment_state(tmp_path, monkeypatch) -> None:
    payments, products, _orders, _product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    session = create_session(payments, order_id)
    assert session.simulation_action_token is not None
    with sqlite3.connect(products.database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_payment_audit
            BEFORE INSERT ON audit_logs
            WHEN NEW.action = 'payment.success_simulated'
            BEGIN
                SELECT RAISE(ABORT, 'forced audit failure');
            END
            """
        )

    with pytest.raises(PaymentDatabaseError):
        payments.complete_session(
            payment_id=session.id,
            action="success",
            simulation_action_token=session.simulation_action_token,
        )

    with sqlite3.connect(products.database_path) as connection:
        status = connection.execute(
            "SELECT status FROM simulated_payments WHERE id = ?", (session.id,)
        ).fetchone()[0]
    assert status == "PENDING"


def test_successful_payment_prevents_reservation_release(tmp_path, monkeypatch) -> None:
    payments, products, orders, product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    session = create_session(payments, order_id)
    assert session.simulation_action_token is not None
    payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )

    with pytest.raises(OrderStateError, match="simulated-success payment"):
        orders.release_order_reservation(
            order_id,
            UUID("00000000-0000-4000-8000-000000000104"),
        )
    assert products.get(product_id).stock_quantity == 5
    assert orders.reservations_for_order(order_id) == [(product_id, 2)]


@pytest.mark.asyncio
async def test_payment_api_rejects_amount_tampering_and_exposes_stable_errors(
    tmp_path, monkeypatch
) -> None:
    payments, products, _orders, _product_id, order_id = prepare_payment(
        tmp_path, monkeypatch
    )
    app = create_payment_api(payments)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        malformed = await client.post(
            "/payments/simulated",
            json={
                "order_id": order_id,
                "idempotency_key": str(PAYMENT_KEY),
                "amount_paise": 1,
            },
            headers={"X-Request-ID": "req-api-invalid"},
        )
        assert malformed.status_code == 422
        assert malformed.json()["error"]["code"] == "INVALID_REQUEST"
        assert "simulation_action_token" not in malformed.text

        created = await client.post(
            "/payments/simulated",
            json={
                "order_id": order_id,
                "idempotency_key": str(PAYMENT_KEY),
            },
            headers={"X-Request-ID": "req-api-create"},
        )
        assert created.status_code == 201
        data = created.json()
        assert data["amount_paise"] == 500
        assert data["status"] == "PENDING"
        assert data["simulation_action_token"]
        assert created.headers["X-Request-ID"].startswith("req_")
        assert created.headers["X-Request-ID"] != "req-api-create"

        mismatch = await client.post(
            f"/payments/simulated/{data['id']}/complete",
            json={
                "order_id": order_id + 1,
                "action": "success",
                "simulation_action_token": data["simulation_action_token"],
            },
            headers={"X-Request-ID": data["simulation_action_token"]},
        )
        assert mismatch.status_code == 403
        assert mismatch.json()["error"]["code"] == "PAYMENT_ORDER_MISMATCH"
        assert data["simulation_action_token"] not in mismatch.text

    with sqlite3.connect(products.database_path) as connection:
        audit_text = json.dumps(
            connection.execute(
                "SELECT request_id, before_json, after_json FROM audit_logs"
            ).fetchall()
        )
    assert data["simulation_action_token"] not in audit_text
