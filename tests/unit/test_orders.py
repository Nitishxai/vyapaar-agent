import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID

import pytest
from pydantic import ValidationError

from apps.mcp_server.inventory.inventory_repository import (
    ProductHasActiveReservationsError,
    ProductRepository,
)
from apps.mcp_server.inventory.inventory_schemas import (
    ProductCreateInput,
    ProductUpdateInput,
)
from apps.mcp_server.orders.order_repository import (
    IdempotencyConflictError,
    InsufficientStockError,
    OrderStateError,
    OrderRepository,
)
from apps.mcp_server.orders.order_schemas import (
    ConfirmOrderInput,
    CreateOrderDraftInput,
    OrderInput,
    OrderParseOutput,
    ParsedOrderItem,
    ReleaseOrderReservationInput,
    SimulatePaymentSuccessInput,
)
from apps.mcp_server.orders.order_service import OrderService

CREATE_KEY = UUID("00000000-0000-4000-8000-000000000001")
CONFIRM_KEY = UUID("00000000-0000-4000-8000-000000000002")
RELEASE_KEY = UUID("00000000-0000-4000-8000-000000000003")
PAYMENT_KEY = UUID("00000000-0000-4000-8000-000000000004")


class StubOrderParser:
    def __init__(self, result: OrderParseOutput) -> None:
        self.result = result
        self.inputs: list[OrderInput] = []

    def parse(self, order: OrderInput) -> OrderParseOutput:
        self.inputs.append(order)
        return self.result


def parsed_item(
    product_name: str = "Tea",
    quantity: int = 2,
    unit: str | None = "pack",
) -> ParsedOrderItem:
    return ParsedOrderItem(
        product_name=product_name,
        quantity=quantity,
        product_evidence=product_name,
        quantity_evidence=str(quantity),
        unit=unit,
        unit_evidence=unit,
    )


def parsed_output(*items: ParsedOrderItem) -> OrderParseOutput:
    return OrderParseOutput(
        status="parsed",
        items=list(items),
        message="Verified order details.",
    )


def create_product(
    repository: ProductRepository,
    *,
    name: str = "Tea",
    sku: str = "TEA-001",
    price: float = 1.23,
    stock: int = 10,
) -> int:
    product = repository.create(
        ProductCreateInput(
            name=name,
            sku=sku,
            unit_price=price,
            stock_quantity=stock,
        )
    )
    return product.product_id


def make_service(
    tmp_path,
    result: OrderParseOutput | None = None,
) -> tuple[OrderService, ProductRepository, OrderRepository]:
    products = ProductRepository(tmp_path / "inventory.sqlite3")
    orders = OrderRepository(products)
    parser = StubOrderParser(result or parsed_output(parsed_item()))
    return OrderService(parser, orders), products, orders


def make_draft(
    service: OrderService,
    *,
    order_text: str = "2 packs tea",
    idempotency_key: UUID = CREATE_KEY,
):
    return service.create_order_draft(
        CreateOrderDraftInput(
            order_text=order_text,
            idempotency_key=idempotency_key,
        )
    )


def confirm(service: OrderService, order_id: int, key: UUID = CONFIRM_KEY):
    return service.confirm_order(
        ConfirmOrderInput(
            order_id=order_id,
            confirmation="CONFIRM",
            idempotency_key=key,
        )
    )


def test_valid_order_draft_snapshots_catalogue_price_in_integer_paise(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products)

    result = make_draft(service)

    assert result.status == "draft"
    assert result.order is not None
    assert result.order.status == "draft"
    assert result.order.total_paise == 246
    assert [item.model_dump() for item in result.order.items] == [
        {
            "product_id": product_id,
            "product_name": "Tea",
            "unit": "pack",
            "quantity": 2,
            "unit_price_paise": 123,
            "line_total_paise": 246,
        }
    ]
    assert products.get(product_id).stock_quantity == 10


def test_order_draft_uses_the_existing_parser_with_the_customer_text(tmp_path) -> None:
    products = ProductRepository(tmp_path / "inventory.sqlite3")
    create_product(products)
    orders = OrderRepository(products)
    parser = StubOrderParser(parsed_output(parsed_item()))
    service = OrderService(parser, orders)

    result = make_draft(service, order_text="  2 packs tea  ")

    assert result.status == "draft"
    assert [item.order_text for item in parser.inputs] == ["2 packs tea"]


def test_order_and_price_snapshots_persist_across_repository_instances(tmp_path) -> None:
    database = tmp_path / "inventory.sqlite3"
    products = ProductRepository(database)
    product_id = create_product(products)
    orders = OrderRepository(products)
    service = OrderService(
        StubOrderParser(parsed_output(parsed_item())),
        orders,
    )
    draft = make_draft(service).order
    assert draft is not None

    products.update(
        ProductUpdateInput(
            product_id=product_id,
            name="Updated Tea",
            unit_price=9.99,
        )
    )
    restarted_orders = OrderRepository(ProductRepository(database))
    persisted = restarted_orders.get_order(draft.order_id)

    assert persisted.items[0].product_name == "Tea"
    assert persisted.items[0].unit == "pack"
    assert persisted.items[0].quantity == 2
    assert persisted.items[0].unit_price_paise == 123
    assert persisted.total_paise == 246
    assert persisted.status == "draft"


def test_corrupt_order_total_is_not_returned_as_a_valid_order(tmp_path) -> None:
    service, products, orders = make_service(tmp_path)
    create_product(products)
    order = make_draft(service).order
    assert order is not None
    with sqlite3.connect(products.database_path) as connection:
        connection.execute(
            "UPDATE orders SET total_paise = 999 WHERE order_id = ?",
            (order.order_id,),
        )

    with pytest.raises(sqlite3.DatabaseError, match="does not match"):
        orders.get_order(order.order_id)


def test_catalogue_prices_with_unrepresentable_precision_are_rejected(tmp_path) -> None:
    service, products, orders = make_service(tmp_path)
    product_id = create_product(products)
    with sqlite3.connect(products.database_path) as connection:
        connection.execute(
            "UPDATE products SET unit_price = 1.234 WHERE product_id = ?",
            (product_id,),
        )

    with pytest.raises(ValueError, match="represented safely in paise"):
        make_draft(service)
    assert orders.count_orders() == 0


def test_catalogue_prices_above_json_safe_integer_are_rejected(tmp_path) -> None:
    service, products, orders = make_service(tmp_path)
    create_product(products, price=90_071_992_547_409.92)

    with pytest.raises(ValueError, match="represented safely in paise"):
        make_draft(service)
    assert orders.count_orders() == 0


def test_order_integer_arithmetic_rejects_overflow(tmp_path) -> None:
    service, products, orders = make_service(
        tmp_path, parsed_output(parsed_item(quantity=2**53 - 1))
    )
    create_product(products)

    with pytest.raises(ValueError, match="line total exceeds"):
        make_draft(service)
    assert orders.count_orders() == 0


def test_order_quantity_above_json_safe_integer_is_rejected(tmp_path) -> None:
    service, products, orders = make_service(
        tmp_path, parsed_output(parsed_item(quantity=2**53))
    )
    create_product(products)

    with pytest.raises(ValueError, match="quantity exceeds"):
        make_draft(service)
    assert orders.count_orders() == 0


def test_unknown_product_returns_clarification_without_persisting_order(tmp_path) -> None:
    service, _products, orders = make_service(tmp_path)

    result = make_draft(service)

    assert result.status == "needs_clarification"
    assert result.order is None
    assert result.unresolved_items[0].product_name == "Tea"
    assert result.unresolved_items[0].reason == "unknown"
    assert orders.count_orders() == 0


def test_ambiguous_catalogue_name_is_not_guessed(tmp_path) -> None:
    service, products, orders = make_service(tmp_path)
    create_product(products, sku="TEA-001")
    create_product(products, name="tea", sku="TEA-002")

    result = make_draft(service)

    assert result.status == "needs_clarification"
    assert result.order is None
    assert result.unresolved_items[0].reason == "ambiguous"
    assert orders.count_orders() == 0


def test_client_cannot_supply_or_manipulate_catalogue_price() -> None:
    with pytest.raises(ValidationError, match="unit_price"):
        CreateOrderDraftInput(
            order_text="2 packs tea",
            idempotency_key=CREATE_KEY,
            unit_price=0.01,
        )


def test_invalid_quantity_is_not_persisted(tmp_path) -> None:
    service, products, orders = make_service(
        tmp_path,
        OrderParseOutput(
            status="needs_clarification",
            items=[],
            message="Please clarify the quantity.",
        ),
    )
    create_product(products)

    result = make_draft(service, order_text="zero tea")

    assert result.status == "needs_clarification"
    assert result.order is None
    assert orders.count_orders() == 0
    with pytest.raises(ValidationError):
        parsed_item(quantity=0)


def test_confirmation_reserves_stock_without_decrementing_inventory(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None

    result = confirm(service, order.order_id)

    assert result.order.status == "confirmed"
    assert result.replayed is False
    assert products.get(product_id).stock_quantity == 3
    assert service.available_stock(product_id) == 1


def test_unavailable_stock_blocks_confirmation_without_partial_reservation(tmp_path) -> None:
    service, products, orders = make_service(
        tmp_path,
        parsed_output(parsed_item("Tea", 2), parsed_item("Coffee", 2, None)),
    )
    tea_id = create_product(products, name="Tea", sku="TEA", stock=10)
    coffee_id = create_product(products, name="Coffee", sku="COFFEE", price=2, stock=1)
    order = make_draft(service).order
    assert order is not None

    with pytest.raises(InsufficientStockError):
        confirm(service, order.order_id)

    assert products.get(tea_id).stock_quantity == 10
    assert products.get(coffee_id).stock_quantity == 1
    assert orders.reservations_for_order(order.order_id) == []
    assert orders.get_order(order.order_id).status == "draft"


def test_repeated_confirmation_with_same_key_is_idempotent(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None

    first = confirm(service, order.order_id)
    replay = confirm(service, order.order_id)

    assert first.order.status == replay.order.status == "confirmed"
    assert first.replayed is False
    assert replay.replayed is True
    assert products.get(product_id).stock_quantity == 3
    assert service.available_stock(product_id) == 1


def test_confirmation_with_different_key_cannot_reserve_twice(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None

    confirm(service, order.order_id)
    with pytest.raises(OrderStateError):
        confirm(
            service,
            order.order_id,
            UUID("00000000-0000-4000-8000-000000000099"),
        )

    assert products.get(product_id).stock_quantity == 3
    assert service.available_stock(product_id) == 1


def test_reserved_stock_cannot_be_deleted_or_reduced_below_the_hold(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None
    confirm(service, order.order_id)

    with pytest.raises(ProductHasActiveReservationsError):
        products.update(ProductUpdateInput(product_id=product_id, stock_quantity=1))
    with pytest.raises(ProductHasActiveReservationsError):
        products.delete(product_id)

    still_available = products.update(
        ProductUpdateInput(product_id=product_id, stock_quantity=4)
    )
    assert still_available is not None
    assert still_available.stock_quantity == 4
    assert service.available_stock(product_id) == 2


def test_concurrent_confirmation_with_same_key_reserves_once(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=2)
    order = make_draft(service).order
    assert order is not None
    barrier = Barrier(2)

    def confirm_concurrently():
        barrier.wait()
        return confirm(service, order.order_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: confirm_concurrently(), range(2)))

    assert sorted(result.replayed for result in results) == [False, True]
    assert products.get(product_id).stock_quantity == 2
    assert service.available_stock(product_id) == 0


def test_concurrent_confirmation_with_different_keys_has_one_winner(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=2)
    order = make_draft(service).order
    assert order is not None
    barrier = Barrier(2)

    def attempt(key: UUID):
        barrier.wait()
        try:
            return confirm(service, order.order_id, key)
        except OrderStateError:
            return None

    other_key = UUID("00000000-0000-4000-8000-000000000005")
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, (CONFIRM_KEY, other_key)))

    assert sum(result is not None for result in results) == 1
    assert products.get(product_id).stock_quantity == 2
    assert service.available_stock(product_id) == 0


def test_concurrent_orders_cannot_reserve_the_same_stock_twice(tmp_path) -> None:
    service, products, orders = make_service(tmp_path)
    product_id = create_product(products, stock=2)
    first_order = make_draft(service, idempotency_key=CREATE_KEY).order
    second_order = make_draft(
        service,
        idempotency_key=UUID("00000000-0000-4000-8000-000000000005"),
    ).order
    assert first_order is not None
    assert second_order is not None
    barrier = Barrier(2)

    def attempt(order_id: int, key: UUID):
        barrier.wait()
        try:
            return confirm(service, order_id, key)
        except InsufficientStockError:
            return None

    first_key = UUID("00000000-0000-4000-8000-000000000006")
    second_key = UUID("00000000-0000-4000-8000-000000000007")
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda args: attempt(*args),
            (
                (first_order.order_id, first_key),
                (second_order.order_id, second_key),
            ),
        ))

    assert sum(result is not None for result in results) == 1
    statuses = {
        orders.get_order(first_order.order_id).status,
        orders.get_order(second_order.order_id).status,
    }
    assert statuses == {"confirmed", "draft"}
    assert products.get(product_id).stock_quantity == 2
    assert service.available_stock(product_id) == 0
    assert sum(
        quantity
        for order_id in (first_order.order_id, second_order.order_id)
        for _reserved_product_id, quantity in orders.reservations_for_order(order_id)
    ) == 2


def test_create_draft_retries_return_one_order_and_reject_key_reuse(tmp_path) -> None:
    service, products, orders = make_service(tmp_path)
    create_product(products)

    first = make_draft(service)
    replay = make_draft(service)

    assert first.order is not None
    assert replay.order is not None
    assert first.order.order_id == replay.order.order_id
    assert replay.replayed is True
    assert orders.count_orders() == 1
    with pytest.raises(IdempotencyConflictError):
        make_draft(service, order_text="3 packs tea")


def test_release_is_idempotent_and_restores_available_stock(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None
    confirm(service, order.order_id)

    request = ReleaseOrderReservationInput(
        order_id=order.order_id,
        confirmation="RELEASE",
        idempotency_key=RELEASE_KEY,
    )
    released = service.release_order_reservation(request)
    replay = service.release_order_reservation(request)

    assert released.order.status == "cancelled"
    assert replay.replayed is True
    assert service.available_stock(product_id) == 3
    assert products.get(product_id).stock_quantity == 3


def test_release_requires_confirmation_and_cannot_release_paid_order(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None
    confirm(service, order.order_id)

    with pytest.raises(ValidationError):
        ReleaseOrderReservationInput(
            order_id=order.order_id,
            confirmation="cancel",
            idempotency_key=RELEASE_KEY,
        )
    with pytest.raises(ValidationError):
        ConfirmOrderInput(
            order_id=order.order_id,
            confirmation="confirmed",
            idempotency_key=CONFIRM_KEY,
        )

    service.simulate_payment_success(
        SimulatePaymentSuccessInput(
            order_id=order.order_id,
            idempotency_key=PAYMENT_KEY,
        )
    )
    with pytest.raises(OrderStateError):
        service.release_order_reservation(
            ReleaseOrderReservationInput(
                order_id=order.order_id,
                confirmation="RELEASE",
                idempotency_key=RELEASE_KEY,
            )
        )
    assert products.get(product_id).stock_quantity == 1


def test_release_database_failure_rolls_back_reservation_deletion(tmp_path) -> None:
    service, products, orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None
    confirm(service, order.order_id)
    with sqlite3.connect(products.database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_order_cancellation
            BEFORE UPDATE OF status ON orders
            WHEN NEW.status = 'cancelled'
            BEGIN
                SELECT RAISE(ABORT, 'forced cancellation failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced cancellation failure"):
        service.release_order_reservation(
            ReleaseOrderReservationInput(
                order_id=order.order_id,
                confirmation="RELEASE",
                idempotency_key=RELEASE_KEY,
            )
        )

    assert orders.get_order(order.order_id).status == "confirmed"
    assert orders.reservations_for_order(order.order_id) == [(product_id, 2)]
    assert products.get(product_id).stock_quantity == 3


def test_stock_is_deducted_only_after_simulated_payment_success(tmp_path) -> None:
    service, products, _orders = make_service(tmp_path)
    product_id = create_product(products, stock=3)
    order = make_draft(service).order
    assert order is not None
    confirm(service, order.order_id)
    assert products.get(product_id).stock_quantity == 3

    paid = service.simulate_payment_success(
        SimulatePaymentSuccessInput(
            order_id=order.order_id,
            idempotency_key=PAYMENT_KEY,
        )
    )

    assert paid.order.status == "paid"
    assert products.get(product_id).stock_quantity == 1
    assert service.available_stock(product_id) == 1
    assert service.simulate_payment_success(
        SimulatePaymentSuccessInput(
            order_id=order.order_id,
            idempotency_key=PAYMENT_KEY,
        )
    ).replayed is True
    assert products.get(product_id).stock_quantity == 1


def test_confirmation_database_failure_rolls_back_all_reservations(tmp_path) -> None:
    service, products, orders = make_service(
        tmp_path,
        parsed_output(parsed_item("Tea", 2), parsed_item("Coffee", 1, None)),
    )
    tea_id = create_product(products, name="Tea", sku="TEA", stock=10)
    coffee_id = create_product(products, name="Coffee", sku="COFFEE", stock=10)
    order = make_draft(service).order
    assert order is not None
    with sqlite3.connect(products.database_path) as connection:
        connection.execute(
            f"""
            CREATE TRIGGER reject_coffee_reservation
            BEFORE INSERT ON stock_reservations
            WHEN NEW.product_id = {coffee_id}
            BEGIN
                SELECT RAISE(ABORT, 'forced reservation failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced reservation failure"):
        confirm(service, order.order_id)

    assert products.get(tea_id).stock_quantity == 10
    assert products.get(coffee_id).stock_quantity == 10
    assert orders.reservations_for_order(order.order_id) == []
    assert orders.get_order(order.order_id).status == "draft"


def test_payment_database_failure_rolls_back_stock_and_keeps_reservation(tmp_path) -> None:
    service, products, orders = make_service(
        tmp_path,
        parsed_output(parsed_item("Tea", 2), parsed_item("Coffee", 1, None)),
    )
    tea_id = create_product(products, name="Tea", sku="TEA", stock=10)
    coffee_id = create_product(products, name="Coffee", sku="COFFEE", stock=10)
    order = make_draft(service).order
    assert order is not None
    confirm(service, order.order_id)
    with sqlite3.connect(products.database_path) as connection:
        connection.execute(
            f"""
            CREATE TRIGGER reject_coffee_payment
            BEFORE UPDATE OF stock_quantity ON products
            WHEN OLD.product_id = {coffee_id}
            BEGIN
                SELECT RAISE(ABORT, 'forced payment failure');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced payment failure"):
        service.simulate_payment_success(
            SimulatePaymentSuccessInput(
                order_id=order.order_id,
                idempotency_key=PAYMENT_KEY,
            )
        )

    assert products.get(tea_id).stock_quantity == 10
    assert products.get(coffee_id).stock_quantity == 10
    assert len(orders.reservations_for_order(order.order_id)) == 2
    assert orders.get_order(order.order_id).status == "confirmed"
