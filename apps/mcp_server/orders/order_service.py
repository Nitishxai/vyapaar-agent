from nitrostack import injectable

from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_repository import (
    OrderRepository,
    order_request_hash,
)
from apps.mcp_server.orders.order_schemas import (
    ConfirmOrderInput,
    CreateOrderDraftInput,
    OrderActionOutput,
    OrderDraftResult,
    OrderIdInput,
    OrderInput,
    OrderParseOutput,
    OrderOutput,
    ReleaseOrderReservationInput,
    SimulatePaymentSuccessInput,
)


@injectable(deps=[OllamaOrderParser, OrderRepository])
class OrderService:
    def __init__(
        self, parser: OllamaOrderParser, orders: OrderRepository
    ) -> None:
        self.parser = parser
        self.orders = orders

    def create_order_draft(self, input: CreateOrderDraftInput) -> OrderDraftResult:
        request_hash = order_request_hash(input.order_text)
        existing = self.orders.find_created_order(
            input.idempotency_key, request_hash
        )
        if existing is not None:
            return existing

        parsed: OrderParseOutput = self.parser.parse(
            OrderInput(order_text=input.order_text)
        )
        if parsed.status != "parsed":
            return OrderDraftResult(
                status="needs_clarification",
                order=None,
                unresolved_items=[],
                message=parsed.message,
            )
        return self.orders.create_order_draft(
            parsed.items,
            input.idempotency_key,
            request_hash,
        )

    def get_order(self, input: OrderIdInput) -> OrderOutput:
        return self.orders.get_order(input.order_id)

    def confirm_order(self, input: ConfirmOrderInput) -> OrderActionOutput:
        return self.orders.confirm_order(input.order_id, input.idempotency_key)

    def release_order_reservation(
        self, input: ReleaseOrderReservationInput
    ) -> OrderActionOutput:
        return self.orders.release_order_reservation(
            input.order_id, input.idempotency_key
        )

    def simulate_payment_success(
        self, input: SimulatePaymentSuccessInput
    ) -> OrderActionOutput:
        return self.orders.simulate_payment_success(
            input.order_id, input.idempotency_key
        )

    def available_stock(self, product_id: int) -> int:
        return self.orders.available_stock(product_id)
