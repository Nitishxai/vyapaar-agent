import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest

from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.inventory.stock_finalization_repository import (
    StockFinalizationRepository,
)
from apps.mcp_server.inventory.stock_finalization_service import (
    StockFinalizationError,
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

CREATE_KEY_1 = UUID("10000000-0000-4000-8000-000000000001")
CONFIRM_KEY_1 = UUID("10000000-0000-4000-8000-000000000002")
PAYMENT_KEY_1 = UUID("10000000-0000-4000-8000-000000000003")
CREATE_KEY_2 = UUID("10000000-0000-4000-8000-000000000011")
CONFIRM_KEY_2 = UUID("10000000-0000-4000-8000-000000000012")
PAYMENT_KEY_2 = UUID("10000000-0000-4000-8000-000000000013")


class TeaSugarOrderParser:
    def __init__(self, items: list[ParsedOrderItem]) -> None:
        self._items = items

    def parse(self, _input: OrderInput) -> OrderParseOutput:
        return OrderParseOutput(
            status="parsed",
            items=self._items,
            message="Order parsed.",
        )


def _setup_env(tmp_path, monkeypatch, *, ttl_seconds: str = "300"):
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("VYAPAAR_PAYMENT_TTL_SECONDS", ttl_seconds)
    db_path = tmp_path / "inventory.sqlite3"
    products = ProductRepository(db_path)
    orders = OrderRepository(products)
    payment_repo = PaymentRepository(orders)
    payment_service = PaymentSimulationService(payment_repo)
    finalization_repo = StockFinalizationRepository(products)
    finalization_service = StockFinalizationService(finalization_repo)
    return db_path, products, orders, payment_service, finalization_service


def _create_confirmed_order(
    orders: OrderRepository,
    items: list[ParsedOrderItem],
    *,
    create_key: UUID,
    confirm_key: UUID,
    order_text: str = "2 packs tea",
) -> int:
    service = OrderService(TeaSugarOrderParser(items), orders)
    draft = service.create_order_draft(
        CreateOrderDraftInput(order_text=order_text, idempotency_key=create_key)
    )
    assert draft.order is not None
    order_id = draft.order.order_id
    service.confirm_order(
        ConfirmOrderInput(
            order_id=order_id,
            confirmation="CONFIRM",
            idempotency_key=confirm_key,
        )
    )
    return order_id


def test_valid_payment_deducts_reserved_stock_and_records_movement_once(
    tmp_path, monkeypatch
) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=5)
    )
    order_id = _create_confirmed_order(
        orders,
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
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    paid = payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )
    assert paid.status == "PAID_SIMULATED"

    result = finalization.confirm_stock_deduction(order_id=order_id, payment_id=session.id)
    assert result.order_id == order_id
    assert result.payment_id == session.id
    assert result.order_status == "paid"
    assert result.payment_status == "PAID_SIMULATED"
    assert len(result.movements) == 1
    assert result.movements[0].product_id == tea.product_id
    assert result.movements[0].quantity_deducted == 2
    assert result.movements[0].remaining_stock == 3

    assert products.get(tea.product_id).stock_quantity == 3
    assert orders.reservations_for_order(order_id) == []
    assert orders.get_order(order_id).status == "paid"
    assert orders.available_stock(tea.product_id) == 3

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        movements = conn.execute(
            "SELECT * FROM stock_movements WHERE order_id = ?", (order_id,)
        ).fetchall()
        assert len(movements) == 1
        assert movements[0]["quantity_delta"] == -2
        assert movements[0]["payment_id"] == session.id
        assert movements[0]["movement_type"] == "ORDER_FINALIZED"

        audits = conn.execute(
            "SELECT action, after_json FROM audit_logs WHERE entity_type = 'order' AND entity_id = ?",
            (str(order_id),),
        ).fetchall()
        assert len(audits) == 1
        assert audits[0]["action"] == "stock.finalized"
        assert json.loads(audits[0]["after_json"])["result"] == "FINALIZED"


def test_failed_payment_cannot_deduct_stock(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=5)
    )
    order_id = _create_confirmed_order(
        orders,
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
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    failed = payments.complete_session(
        payment_id=session.id,
        action="failure",
        simulation_action_token=session.simulation_action_token,
    )
    assert failed.status == "PAYMENT_FAILED"

    with pytest.raises(StockFinalizationError) as exc:
        finalization.confirm_stock_deduction(order_id=order_id, payment_id=session.id)
    assert exc.value.code == "PAYMENT_NOT_PAID"

    assert products.get(tea.product_id).stock_quantity == 5
    assert orders.reservations_for_order(order_id) == [(tea.product_id, 2)]
    assert orders.get_order(order_id).status == "confirmed"
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0] == 0
        rejected = conn.execute(
            "SELECT action, after_json FROM audit_logs WHERE action = 'stock.finalization_rejected'"
        ).fetchall()
        assert len(rejected) == 1
        assert "PAYMENT_NOT_PAID" in rejected[0][1]


def test_expired_payment_cannot_deduct_stock(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(
        tmp_path, monkeypatch, ttl_seconds="1"
    )
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=5)
    )
    order_id = _create_confirmed_order(
        orders,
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
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE simulated_payments SET expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?",
            (session.id,),
        )

    with pytest.raises(StockFinalizationError) as exc:
        finalization.confirm_stock_deduction(order_id=order_id, payment_id=session.id)
    assert exc.value.code == "PAYMENT_EXPIRED"

    assert products.get(tea.product_id).stock_quantity == 5
    assert orders.get_order(order_id).status == "confirmed"
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0] == 0


def test_missing_reservation_is_rejected(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=5)
    )
    order_id = _create_confirmed_order(
        orders,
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
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM stock_reservations WHERE order_id = ?", (order_id,))

    with pytest.raises(StockFinalizationError) as exc:
        finalization.confirm_stock_deduction(order_id=order_id, payment_id=session.id)
    assert exc.value.code == "RESERVATION_MISSING"
    assert products.get(tea.product_id).stock_quantity == 5
    assert orders.get_order(order_id).status == "confirmed"


def test_duplicate_completion_does_not_deduct_twice(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=5)
    )
    order_id = _create_confirmed_order(
        orders,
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
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )

    first = finalization.confirm_stock_deduction(order_id=order_id, payment_id=session.id)
    assert first.order_status == "paid"

    with pytest.raises(StockFinalizationError) as exc:
        finalization.confirm_stock_deduction(order_id=order_id, payment_id=session.id)
    assert exc.value.code == "ORDER_ALREADY_FINALIZED"
    assert products.get(tea.product_id).stock_quantity == 3
    with sqlite3.connect(db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE order_id = ?", (order_id,)
            ).fetchone()[0]
            == 1
        )


def test_concurrent_finalization_cannot_oversell(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=3)
    )
    order_id = _create_confirmed_order(
        orders,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=3,
                product_evidence="Tea",
                quantity_evidence="3",
                unit="pack",
                unit_evidence="packs",
            )
        ],
        create_key=CREATE_KEY_1,
        confirm_key=CONFIRM_KEY_1,
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )

    def attempt(_idx: int):
        try:
            return finalization.confirm_stock_deduction(
                order_id=order_id, payment_id=session.id
            )
        except StockFinalizationError as err:
            return err.code

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(attempt, range(6)))

    successes = [r for r in results if not isinstance(r, str)]
    failures = [r for r in results if isinstance(r, str)]
    assert len(successes) == 1
    assert len(failures) == 5
    assert all(code == "ORDER_ALREADY_FINALIZED" for code in failures)
    assert products.get(tea.product_id).stock_quantity == 0
    with sqlite3.connect(db_path) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE order_id = ?", (order_id,)
            ).fetchone()[0]
            == 1
        )


def test_database_rollback_restores_all_previous_values(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=5)
    )
    sugar = products.create(
        ProductCreateInput(name="Sugar", sku="SUG-001", unit_price=40.0, unit="kg", stock_quantity=5)
    )
    order_id = _create_confirmed_order(
        orders,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=2,
                product_evidence="Tea",
                quantity_evidence="2",
                unit="pack",
                unit_evidence="packs",
            ),
            ParsedOrderItem(
                product_name="Sugar",
                quantity=4,
                product_evidence="Sugar",
                quantity_evidence="4",
                unit="kg",
                unit_evidence="kg",
            ),
        ],
        create_key=CREATE_KEY_1,
        confirm_key=CONFIRM_KEY_1,
        order_text="2 packs tea and 4 kg sugar",
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )

    # Simulate physical stock dropping below reserved amount for the second item (Sugar)
    # after the first item (Tea) has enough stock, forcing a mid-transaction rollback.
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE products SET stock_quantity = 2 WHERE product_id = ?",
            (sugar.product_id,),
        )

    with pytest.raises(StockFinalizationError) as exc:
        finalization.confirm_stock_deduction(order_id=order_id, payment_id=session.id)
    assert exc.value.code == "INSUFFICIENT_STOCK"

    # Tea must NOT be deducted either; all values must be rolled back!
    assert products.get(tea.product_id).stock_quantity == 5
    assert products.get(sugar.product_id).stock_quantity == 2
    assert orders.get_order(order_id).status == "confirmed"
    assert sorted(orders.reservations_for_order(order_id)) == sorted(
        [(tea.product_id, 2), (sugar.product_id, 4)]
    )
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_logs WHERE action = 'stock.finalized'"
            ).fetchone()[0]
            == 0
        )


def test_invalid_payment_order_association_is_rejected(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    tea = products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=10)
    )
    order_1 = _create_confirmed_order(
        orders,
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
    )
    order_2 = _create_confirmed_order(
        orders,
        [
            ParsedOrderItem(
                product_name="Tea",
                quantity=3,
                product_evidence="Tea",
                quantity_evidence="3",
                unit="pack",
                unit_evidence="packs",
            )
        ],
        create_key=CREATE_KEY_2,
        confirm_key=CONFIRM_KEY_2,
    )
    session_2 = payments.create_session(order_id=order_2, idempotency_key=PAYMENT_KEY_2)
    assert session_2.simulation_action_token is not None
    payments.complete_session(
        payment_id=session_2.id,
        action="success",
        simulation_action_token=session_2.simulation_action_token,
    )

    with pytest.raises(StockFinalizationError) as exc:
        finalization.confirm_stock_deduction(order_id=order_1, payment_id=session_2.id)
    assert exc.value.code == "PAYMENT_ORDER_MISMATCH"
    assert products.get(tea.product_id).stock_quantity == 10
    assert orders.get_order(order_1).status == "confirmed"
    assert orders.get_order(order_2).status == "confirmed"


def test_unauthorized_actor_is_rejected_and_audited(tmp_path, monkeypatch) -> None:
    db_path, products, orders, payments, finalization = _setup_env(tmp_path, monkeypatch)
    products.create(
        ProductCreateInput(name="Tea", sku="TEA-001", unit_price=25.0, unit="pack", stock_quantity=5)
    )
    order_id = _create_confirmed_order(
        orders,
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
    )
    session = payments.create_session(order_id=order_id, idempotency_key=PAYMENT_KEY_1)
    assert session.simulation_action_token is not None
    payments.complete_session(
        payment_id=session.id,
        action="success",
        simulation_action_token=session.simulation_action_token,
    )

    with pytest.raises(StockFinalizationError) as exc:
        finalization.confirm_stock_deduction(
            order_id=order_id,
            payment_id=session.id,
            actor_type="browser",
            actor_id="untrusted-client",
        )
    assert exc.value.code == "UNAUTHORIZED_ACTOR"
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT actor_type, action, after_json FROM audit_logs WHERE action = 'stock.finalization_rejected'"
        ).fetchone()
        assert row is not None
        assert row[0] == "browser"
        assert "UNAUTHORIZED_ACTOR" in row[2]
