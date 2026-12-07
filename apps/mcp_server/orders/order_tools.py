import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import TypeVar

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from nitrostack import ExecutionContext, injectable, tool
from nitrostack.core.decorators import ToolAnnotations

from apps.mcp_server.orders.order_parser import (
    OllamaOrderParser,
    OrderParserUnavailableError,
    parse_with_catalogue_fallback,
)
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
)
from apps.mcp_server.orders.order_service import OrderService
from apps.mcp_server.system.agent_trace_service import AgentTraceService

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


@injectable(deps=[OllamaOrderParser, OrderService, AgentTraceService])
class OrderTools:
    def __init__(
        self,
        parser: OllamaOrderParser,
        orders: OrderService,
        trace_service: AgentTraceService | None = None,
    ) -> None:
        self.parser = parser
        self.orders = orders
        self._trace_service = trace_service

    def _trace(self) -> AgentTraceService:
        if self._trace_service is None:
            self._trace_service = AgentTraceService.resolve_for_db(
                self.orders.orders.database_path
            )
        return self._trace_service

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
        def _run() -> object:
            with self._trace().trace_run(
                trigger_source="mcp_tool",
                operation_name="create_order_draft",
                actor_type="mcp",
                actor_id="order_tools",
                correlation_id=getattr(context, "request_id", None),
            ):
                return _run_database_operation(
                    lambda: self.orders.create_order_draft(input)
                )

        result = await asyncio.to_thread(_run)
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
        with self._trace().trace_run(
            trigger_source="mcp_tool",
            operation_name="confirm_order",
            actor_type="mcp",
            actor_id="order_tools",
            correlation_id=getattr(context, "request_id", None),
            metadata={"order_id": input.order_id},
        ):
            result = _run_database_operation(
                lambda: self.orders.confirm_order(input)
            )
        return result.model_dump(mode="json")

    @tool(
        name="release_order_reservation",
        description=(
            "Cancel a confirmed order and release its stock reservation only when "
            "no payment is pending or simulated-successful. Requires "
            "confirmation='RELEASE' and a UUID idempotency key."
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
        with self._trace().trace_run(
            trigger_source="mcp_tool",
            operation_name="release_order_reservation",
            actor_type="mcp",
            actor_id="order_tools",
            correlation_id=getattr(context, "request_id", None),
            metadata={"order_id": input.order_id},
        ):
            result = _run_database_operation(
                lambda: self.orders.release_order_reservation(input)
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
        def _run() -> object:
            trace = self._trace()
            with trace.trace_run(
                trigger_source="mcp_tool",
                operation_name="parse_customer_order",
                actor_type="mcp",
                actor_id="order_tools",
                correlation_id=getattr(context, "request_id", None),
            ):
                with trace.trace_step(
                    step_name="ollama_parse_order",
                    component="ollama_parser",
                ) as step_summary:
                    try:
                        parsed = self.parser.parse(input)
                    except OrderParserUnavailableError:
                        if getattr(self.parser, '_explicit_api_url', False):
                            raise
                        active_products = ProductRepository(
                            self.orders.orders.database_path
                        ).list_products(include_inactive=False)
                        parsed = parse_with_catalogue_fallback(
                            input.order_text, active_products
                        )
                        step_summary["fallback_used"] = True
                    step_summary["parse_status"] = parsed.status
                    step_summary["item_count"] = len(parsed.items)
                    return parsed

        result = await asyncio.to_thread(_run)
        return result.model_dump(mode="json")
