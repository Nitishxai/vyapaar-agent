import hashlib
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from uuid import UUID, uuid4

from nitrostack import injectable

from apps.mcp_server.billing.payment_repository import (
    PaymentAction,
    PaymentRepository,
    PaymentRepositoryError,
)
from apps.mcp_server.billing.payment_schemas import PaymentSessionOutput
from apps.mcp_server.system.agent_trace_service import AgentTraceService

logger = logging.getLogger(__name__)


class PaymentSimulationError(Exception):
    def __init__(
        self, code: str, message: str, status_code: int = 409
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class PaymentDatabaseError(PaymentSimulationError):
    def __init__(self) -> None:
        super().__init__(
            "PAYMENT_DATABASE_UNAVAILABLE",
            "The local payment database is unavailable. Retry the request.",
            503,
        )


@injectable(deps=[PaymentRepository, AgentTraceService])
class PaymentSimulationService:
    def __init__(
        self,
        payments: PaymentRepository,
        trace_service: AgentTraceService | None = None,
    ) -> None:
        self.payments = payments
        self._trace_service = trace_service
        demo_setting = os.environ.get("VYAPAAR_DEMO_MODE", "false").strip().lower()
        if demo_setting not in {"true", "false"}:
            raise RuntimeError("VYAPAAR_DEMO_MODE must be set to 'true' or 'false'.")
        self.demo_mode_active = demo_setting == "true"

        ttl_setting = os.environ.get("VYAPAAR_PAYMENT_TTL_SECONDS", "300")
        try:
            self.session_ttl_seconds = int(ttl_setting)
        except ValueError as error:
            raise RuntimeError(
                "VYAPAAR_PAYMENT_TTL_SECONDS must be between 1 and 86400."
            ) from error
        if not 1 <= self.session_ttl_seconds <= 86_400:
            raise RuntimeError(
                "VYAPAAR_PAYMENT_TTL_SECONDS must be between 1 and 86400."
            )

    def _trace(self) -> AgentTraceService:
        if self._trace_service is None:
            self._trace_service = AgentTraceService.resolve_for_db(
                self.payments.database_path
            )
        return self._trace_service

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _status_code(error: PaymentRepositoryError) -> int:
        return {
            "ORDER_NOT_FOUND": 404,
            "PAYMENT_NOT_FOUND": 404,
            "INVALID_SIMULATION_TOKEN": 403,
            "PAYMENT_ORDER_MISMATCH": 403,
            "ORDER_STATE_INVALID": 409,
            "ACTIVE_PAYMENT_EXISTS": 409,
            "PAYMENT_ALREADY_FINALIZED": 409,
            "IDEMPOTENCY_CONFLICT": 409,
        }.get(error.code, 400)

    def _record_rejection(
        self,
        *,
        action: str,
        result: str,
        payment_id: int | None,
        order_id: int | None,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> None:
        try:
            self.payments.record_rejected_action(
                action=action,
                result=result,
                payment_id=payment_id,
                order_id=order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            )
        except sqlite3.Error as error:
            logger.exception("Could not persist rejected payment action")
            raise PaymentDatabaseError() from error

    def _translate_repository_error(
        self,
        error: PaymentRepositoryError,
        *,
        action: str,
        payment_id: int | None,
        order_id: int | None,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> PaymentSimulationError:
        self._record_rejection(
            action=action,
            result=error.code,
            payment_id=payment_id,
            order_id=order_id,
            actor_type=actor_type,
            actor_id=actor_id,
            request_id=request_id,
        )
        return PaymentSimulationError(
            error.code, str(error), self._status_code(error)
        )

    def create_session(
        self,
        *,
        order_id: int,
        idempotency_key: UUID,
        actor_type: str = "customer_web",
        actor_id: str = "web",
        request_id: str | None = None,
    ) -> PaymentSessionOutput:
        request_id = request_id or f"req_{uuid4().hex}"
        now = self._now()
        action_token = token_urlsafe(32) if self.demo_mode_active else None
        try:
            payment, _ = self.payments.create_session(
                order_id=order_id,
                idempotency_key=idempotency_key,
                simulated_reference=f"SIM-{uuid4().hex.upper()}",
                action_token_hash=(
                    self._token_hash(action_token) if action_token is not None else None
                ),
                now=now.isoformat(),
                expires_at=(
                    now + timedelta(seconds=self.session_ttl_seconds)
                ).isoformat(),
                demo_mode_active=self.demo_mode_active,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            )
        except PaymentRepositoryError as error:
            raise self._translate_repository_error(
                error,
                action="session_create",
                payment_id=None,
                order_id=order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            ) from error
        except sqlite3.Error as error:
            logger.exception("Payment session creation failed")
            raise PaymentDatabaseError() from error

        trace = self._trace()
        trace.emit_business_event(
            event_type="payment.simulated",
            entity_type="simulated_payment",
            entity_id=payment["id"],
            payload={
                "payment_id": payment["id"],
                "order_id": payment["order_id"],
                "status": payment["status"],
                "amount_paise": payment["amount_paise"],
            },
        )
        return PaymentSessionOutput(
            **payment,
            demo_mode_active=self.demo_mode_active,
            simulation_action_token=(
                action_token if payment["status"] == "PENDING" else None
            ),
        )

    def get_session(
        self,
        payment_id: int,
        *,
        actor_type: str = "customer_web",
        actor_id: str = "web",
        request_id: str | None = None,
    ) -> PaymentSessionOutput:
        request_id = request_id or f"req_{uuid4().hex}"
        try:
            payment = self.payments.get_session(
                payment_id, now=self._now().isoformat(), request_id=request_id
            )
        except PaymentRepositoryError as error:
            raise self._translate_repository_error(
                error,
                action="session_read",
                payment_id=payment_id,
                order_id=None,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            ) from error
        except sqlite3.Error as error:
            logger.exception("Payment session lookup failed")
            raise PaymentDatabaseError() from error
        return PaymentSessionOutput(
            **payment,
            demo_mode_active=self.demo_mode_active,
            simulation_action_token=None,
        )

    def complete_session(
        self,
        *,
        payment_id: int,
        action: PaymentAction,
        simulation_action_token: str,
        expected_order_id: int | None = None,
        actor_type: str = "customer_web",
        actor_id: str = "web",
        request_id: str | None = None,
    ) -> PaymentSessionOutput:
        request_id = request_id or f"req_{uuid4().hex}"
        if not self.demo_mode_active:
            self._record_rejection(
                action=action,
                result="DEMO_MODE_DISABLED",
                payment_id=payment_id,
                order_id=expected_order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            )
            raise PaymentSimulationError(
                "DEMO_MODE_DISABLED",
                "Payment simulation actions are disabled outside demo mode.",
                403,
            )

        try:
            payment = self.payments.complete_session(
                payment_id=payment_id,
                expected_order_id=expected_order_id,
                action=action,
                action_token_hash=self._token_hash(simulation_action_token),
                now=self._now().isoformat(),
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            )
        except PaymentRepositoryError as error:
            raise self._translate_repository_error(
                error,
                action=action,
                payment_id=payment_id,
                order_id=expected_order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            ) from error
        except sqlite3.Error as error:
            logger.exception("Payment simulation action failed")
            raise PaymentDatabaseError() from error
        self._trace().emit_business_event(
            event_type="payment.simulated",
            entity_type="simulated_payment",
            entity_id=payment["id"],
            payload={
                "payment_id": payment["id"],
                "order_id": payment["order_id"],
                "status": payment["status"],
                "amount_paise": payment["amount_paise"],
            },
        )
        return PaymentSessionOutput(
            **payment,
            demo_mode_active=self.demo_mode_active,
            simulation_action_token=None,
        )

    def record_rejected_action(
        self,
        *,
        action: str,
        result: str,
        payment_id: int | None,
        order_id: int | None,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> None:
        try:
            self.payments.record_rejected_action(
                action=action,
                result=result,
                payment_id=payment_id,
                order_id=order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            )
        except sqlite3.Error as error:
            logger.exception("Could not persist rejected payment action")
            raise PaymentDatabaseError() from error
