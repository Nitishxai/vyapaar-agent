import logging
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_schemas import ConfirmStockDeductionOutput
from apps.mcp_server.system.agent_trace_service import AgentTraceService
from apps.mcp_server.inventory.stock_finalization_repository import (
    FinalizationRepositoryError,
    StockFinalizationRepository,
)

logger = logging.getLogger(__name__)

AUTHORIZED_FINALIZATION_ACTORS = frozenset({"mcp", "system", "inventory_service"})


class StockFinalizationError(ValueError):
    def __init__(
        self, code: str, message: str, status_code: int = 409
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class StockFinalizationDatabaseError(StockFinalizationError):
    def __init__(self) -> None:
        super().__init__(
            "STOCK_DATABASE_UNAVAILABLE",
            "The inventory database operation failed. Check local database access and retry.",
            503,
        )


@injectable(deps=[StockFinalizationRepository, AgentTraceService])
class StockFinalizationService:
    def __init__(
        self,
        repository: StockFinalizationRepository,
        trace_service: AgentTraceService | None = None,
    ) -> None:
        self.repository = repository
        self._trace_service = trace_service

    def _trace(self) -> AgentTraceService:
        if self._trace_service is None:
            self._trace_service = AgentTraceService.resolve_for_db(
                self.repository.database_path
            )
        return self._trace_service

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _status_code(error: FinalizationRepositoryError) -> int:
        return {
            "ORDER_NOT_FOUND": 404,
            "PAYMENT_NOT_FOUND": 404,
            "PRODUCT_NOT_FOUND": 404,
            "PAYMENT_ORDER_MISMATCH": 403,
            "PAYMENT_EXPIRED": 409,
            "PAYMENT_NOT_PAID": 409,
            "ORDER_ALREADY_FINALIZED": 409,
            "ORDER_STATE_INVALID": 409,
            "DUPLICATE_STOCK_DEDUCTION": 409,
            "RESERVATION_MISSING": 409,
            "RESERVATION_INVALID": 409,
            "INSUFFICIENT_STOCK": 409,
        }.get(error.code, 400)

    def _record_rejection(
        self,
        *,
        action: str,
        result: str,
        order_id: int | None,
        payment_id: int | None,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> None:
        try:
            self.repository.record_rejected_action(
                action=action,
                result=result,
                order_id=order_id,
                payment_id=payment_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            )
        except sqlite3.Error as error:
            logger.exception("Could not persist rejected stock finalization action")
            raise StockFinalizationDatabaseError() from error

    def confirm_stock_deduction(
        self,
        *,
        order_id: int,
        payment_id: int,
        actor_type: str = "mcp",
        actor_id: str = "inventory_tools",
        request_id: str | None = None,
    ) -> ConfirmStockDeductionOutput:
        req_id = request_id or f"req_{uuid4().hex}"
        normalized_actor_type = actor_type.strip()
        normalized_actor_id = actor_id.strip()

        if (
            normalized_actor_type not in AUTHORIZED_FINALIZATION_ACTORS
            or not normalized_actor_id
        ):
            self._record_rejection(
                action="confirm_stock_deduction",
                result="UNAUTHORIZED_ACTOR",
                order_id=order_id,
                payment_id=payment_id,
                actor_type=normalized_actor_type or "unknown",
                actor_id=normalized_actor_id or "unknown",
                request_id=req_id,
            )
            raise StockFinalizationError(
                "UNAUTHORIZED_ACTOR",
                "Actor is not authorized to finalize stock deduction.",
                403,
            )

        try:
            trace = self._trace()
            with trace.trace_step(
                step_name="finalize_stock_deduction",
                component="stock_finalization",
                summary={"order_id": order_id, "payment_id": payment_id},
            ) as step_summary:
                result = self.repository.confirm_stock_deduction(
                    order_id=order_id,
                    payment_id=payment_id,
                    actor_type=normalized_actor_type,
                    actor_id=normalized_actor_id,
                    request_id=req_id,
                    now=self._now().isoformat(),
                )
                step_summary["order_status"] = result.order_status
            trace.emit_business_event(
                event_type="inventory.updated",
                entity_type="order",
                entity_id=order_id,
                payload={"order_id": order_id, "payment_id": payment_id, "action": "stock_finalized"},
            )
            trace.emit_business_event(
                event_type="order.updated",
                entity_type="order",
                entity_id=order_id,
                payload={"order_id": order_id, "status": result.order_status},
            )
            return result
        except FinalizationRepositoryError as error:
            self._record_rejection(
                action="confirm_stock_deduction",
                result=error.code,
                order_id=order_id,
                payment_id=payment_id,
                actor_type=normalized_actor_type,
                actor_id=normalized_actor_id,
                request_id=req_id,
            )
            raise StockFinalizationError(
                error.code, str(error), self._status_code(error)
            ) from error
        except sqlite3.Error as error:
            logger.exception("Stock finalization database operation failed")
            raise StockFinalizationDatabaseError() from error
