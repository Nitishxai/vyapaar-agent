from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository

from apps.mcp_server.orders.order_parser import (
    OllamaOrderParser,
    OrderParserUnavailableError,
    parse_with_catalogue_fallback,
)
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
)
from apps.mcp_server.system.agent_trace_service import AgentTraceService


@injectable(deps=[OllamaOrderParser, OrderRepository, AgentTraceService])
class OrderService:
    def __init__(
        self,
        parser: OllamaOrderParser,
        orders: OrderRepository,
        trace_service: AgentTraceService | None = None,
    ) -> None:
        self.parser = parser
        self.orders = orders
        self._trace_service = trace_service

    def _trace(self) -> AgentTraceService:
        if self._trace_service is None:
            self._trace_service = AgentTraceService.resolve_for_db(
                self.orders.database_path
            )
        return self._trace_service

    def create_order_draft(self, input: CreateOrderDraftInput) -> OrderDraftResult:
        trace = self._trace()
        request_hash = order_request_hash(input.order_text)
        with trace.trace_step(
            step_name="idempotency_lookup",
            component="order_service",
        ) as step_summary:
            existing = self.orders.find_created_order(
                input.idempotency_key, request_hash
            )
            step_summary["cache_hit"] = existing is not None
        if existing is not None:
            return existing

        with trace.trace_step(
            step_name="ollama_parse_order",
            component="ollama_parser",
        ) as step_summary:
            try:
                parsed: OrderParseOutput = self.parser.parse(
                    OrderInput(order_text=input.order_text)
                )
            except OrderParserUnavailableError:
                if getattr(self.parser, '_explicit_api_url', False):
                    raise
                active_products = ProductRepository(self.orders.database_path).list_products(
                    include_inactive=False
                )
                parsed = parse_with_catalogue_fallback(
                    input.order_text, active_products
                )
                step_summary["fallback_used"] = True
            step_summary["parse_status"] = parsed.status
            step_summary["item_count"] = len(parsed.items)

        if parsed.status != "parsed":
            return OrderDraftResult(
                status="needs_clarification",
                order=None,
                unresolved_items=[],
                message=parsed.message,
            )

        with trace.trace_step(
            step_name="persist_order_draft",
            component="order_repository",
        ) as step_summary:
            result = self.orders.create_order_draft(
                parsed.items,
                input.idempotency_key,
                request_hash,
            )
            step_summary["draft_status"] = result.status
            if result.order is not None:
                step_summary["order_id"] = result.order.order_id
                step_summary["total_paise"] = result.order.total_paise
        if result.order is not None:
            trace.emit_business_event(
                event_type="order.updated",
                entity_type="order",
                entity_id=result.order.order_id,
                payload={
                    "order_id": result.order.order_id,
                    "status": result.order.status,
                    "total_paise": result.order.total_paise,
                },
            )
        return result

    def get_order(self, input: OrderIdInput) -> OrderOutput:
        return self.orders.get_order(input.order_id)

    def confirm_order(self, input: ConfirmOrderInput) -> OrderActionOutput:
        trace = self._trace()
        with trace.trace_step(
            step_name="reserve_order_stock",
            component="order_repository",
            summary={"order_id": input.order_id},
        ) as step_summary:
            result = self.orders.confirm_order(input.order_id, input.idempotency_key)
            step_summary["status"] = result.order.status
        trace.emit_business_event(
            event_type="order.updated",
            entity_type="order",
            entity_id=result.order.order_id,
            payload={"order_id": result.order.order_id, "status": result.order.status},
        )
        return result

    def release_order_reservation(
        self, input: ReleaseOrderReservationInput
    ) -> OrderActionOutput:
        trace = self._trace()
        with trace.trace_step(
            step_name="release_order_reservation",
            component="order_repository",
            summary={"order_id": input.order_id},
        ) as step_summary:
            result = self.orders.release_order_reservation(
                input.order_id, input.idempotency_key
            )
            step_summary["status"] = result.order.status
        trace.emit_business_event(
            event_type="order.updated",
            entity_type="order",
            entity_id=result.order.order_id,
            payload={"order_id": result.order.order_id, "status": result.order.status},
        )
        return result

    def available_stock(self, product_id: int) -> int:
        return self.orders.available_stock(product_id)
