import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import TypeVar

from nitrostack import ExecutionContext, injectable, tool
from nitrostack.core.decorators import ToolAnnotations

from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_schemas import (
    ConfirmOrderInput,
    CreateOrderDraftInput,
    OrderActionOutput,
    OrderDraftResult,
    OrderIdInput,
    OrderInput,
    OrderOutput,
    OrderParseOutput,
    ReleaseOrderReservationInput,
    SimulatePaymentSuccessInput,
)
from apps.mcp_server.orders.order_service import OrderService

logger = logging.getLogger(__name__)
Result = TypeVar("Result")


def _run_database_operation(operation: Callable[[], Result]) -> Result:
    try:
        return operation()
    except sqlite3.Error as error:
        logger.exception("Order database operation failed")
        raise RuntimeError(
            "The order database operation failed. Check local database access and retry."
        ) from error


@injectable(deps=[OllamaOrderParser, OrderService])
class OrderTools:
    def __init__(self, parser: OllamaOrderParser, orders: OrderService) -> None:
        self.parser = parser
        self.orders = orders

    @tool(
        name="create_order_draft",
        description=(
            "Parse a customer request with local Ollama, match exact catalogue "
            "product names, and persist a draft priced from SQLite. Does not reserve "
            "or deduct stock. Requires a UUID idempotency key."
        ),
        input_schema=CreateOrderDraftInput,
        output_schema=OrderDraftResult,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def create_order_draft(
        self, input: CreateOrderDraftInput, context: ExecutionContext
    ) -> dict:
        context.logger.info("Creating a catalogue-priced order draft")
        result = await asyncio.to_thread(
            lambda: _run_database_operation(
                lambda: self.orders.create_order_draft(input)
            )
        )
        return result.model_dump(mode="json")

    @tool(
        name="get_order",
        description="Read a persisted order and its immutable product/price snapshots.",
        input_schema=OrderIdInput,
        output_schema=OrderOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def get_order(self, input: OrderIdInput, context: ExecutionContext) -> dict:
        context.logger.info(f"Reading order {input.order_id}")
        result = _run_database_operation(lambda: self.orders.get_order(input))
        return result.model_dump(mode="json")

    @tool(
        name="confirm_order",
        description=(
            "Confirm a draft only after explicit customer approval. Atomically "
            "reserves available stock without deducting inventory. Requires "
            "confirmation='CONFIRM' and a UUID idempotency key."
        ),
        input_schema=ConfirmOrderInput,
        output_schema=OrderActionOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def confirm_order(
        self, input: ConfirmOrderInput, context: ExecutionContext
    ) -> dict:
        context.logger.info(f"Confirming order {input.order_id}")
        result = _run_database_operation(
            lambda: self.orders.confirm_order(input)
        )
        return result.model_dump(mode="json")

    @tool(
        name="release_order_reservation",
        description=(
            "Cancel a confirmed order and release its stock reservation before "
            "payment. Requires confirmation='RELEASE' and a UUID idempotency key."
        ),
        input_schema=ReleaseOrderReservationInput,
        output_schema=OrderActionOutput,
        annotations=ToolAnnotations(
            destructive_hint=True,
            idempotent_hint=True,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def release_order_reservation(
        self, input: ReleaseOrderReservationInput, context: ExecutionContext
    ) -> dict:
        context.logger.info(f"Releasing reservation for order {input.order_id}")
        result = _run_database_operation(
            lambda: self.orders.release_order_reservation(input)
        )
        return result.model_dump(mode="json")

    @tool(
        name="simulate_order_payment_success",
        description=(
            "Local payment simulation only. After a confirmed order has an intact "
            "reservation, atomically deduct reserved quantities from stock and mark "
            "the order paid. This does not contact a payment gateway."
        ),
        input_schema=SimulatePaymentSuccessInput,
        output_schema=OrderActionOutput,
        annotations=ToolAnnotations(
            destructive_hint=True,
            idempotent_hint=True,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def simulate_order_payment_success(
        self, input: SimulatePaymentSuccessInput, context: ExecutionContext
    ) -> dict:
        context.logger.info(f"Simulating payment success for order {input.order_id}")
        result = _run_database_operation(
            lambda: self.orders.simulate_payment_success(input)
        )
        return result.model_dump(mode="json")

    @tool(
        name="parse_customer_order",
        description=(
            "Extract explicitly stated products, quantities, and supported units "
            "from a customer order in Hindi, Hinglish, or English. Uses local Ollama only."
        ),
        input_schema=OrderInput,
        output_schema=OrderParseOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def parse_customer_order(
        self, input: OrderInput, context: ExecutionContext
    ) -> dict:
        context.logger.info("Parsing customer order with local Ollama")
        result = await asyncio.to_thread(self.parser.parse, input)
        return result.model_dump(mode="json")
