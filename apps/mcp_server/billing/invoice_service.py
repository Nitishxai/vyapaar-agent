import hashlib
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from uuid import UUID, uuid4

from nitrostack import injectable

from apps.mcp_server.billing.invoice_pdf import render_invoice_pdf
from apps.mcp_server.billing.invoice_repository import (
    InvoiceRepository,
    InvoiceRepositoryError,
)
from apps.mcp_server.billing.invoice_schemas import InvoiceMetadataOutput
from apps.mcp_server.system.agent_trace_service import AgentTraceService

logger = logging.getLogger(__name__)


class InvoiceServiceError(Exception):
    def __init__(
        self, code: str, message: str, status_code: int = 409
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class InvoiceDatabaseError(InvoiceServiceError):
    def __init__(self) -> None:
        super().__init__(
            "INVOICE_DATABASE_UNAVAILABLE",
            "The local invoice database is unavailable. Retry the request.",
            503,
        )


class InvoicePdfGenerationError(InvoiceServiceError):
    def __init__(self) -> None:
        super().__init__(
            "INVOICE_PDF_GENERATION_FAILED",
            "Could not generate the invoice PDF. No order or payment records were modified.",
            500,
        )


@injectable(deps=[InvoiceRepository, AgentTraceService])
class InvoiceService:
    def __init__(
        self,
        repository: InvoiceRepository,
        trace_service: AgentTraceService | None = None,
    ) -> None:
        self.repository = repository
        self._trace_service = trace_service
        ttl_setting = os.environ.get("VYAPAAR_INVOICE_TOKEN_TTL_SECONDS", "900")
        try:
            self.token_ttl_seconds = int(ttl_setting)
        except ValueError as error:
            raise RuntimeError(
                "VYAPAAR_INVOICE_TOKEN_TTL_SECONDS must be between 1 and 86400."
            ) from error
        if not 1 <= self.token_ttl_seconds <= 86_400:
            raise RuntimeError(
                "VYAPAAR_INVOICE_TOKEN_TTL_SECONDS must be between 1 and 86400."
            )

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
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def safe_filename(invoice_number: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9_-]", "", invoice_number)
        return f"{cleaned or 'invoice'}.pdf"

    @staticmethod
    def _status_code(error: InvoiceRepositoryError) -> int:
        return {
            "ORDER_NOT_FOUND": 404,
            "PAYMENT_NOT_FOUND": 404,
            "INVOICE_NOT_FOUND": 404,
            "INVOICE_TOKEN_EXPIRED": 401,
            "PAYMENT_ORDER_MISMATCH": 403,
            "INVALID_PAYMENT_REFERENCE": 403,
            "INVALID_PAYMENT_AUTHORIZATION": 403,
            "INVALID_INVOICE_TOKEN": 403,
            "ORDER_NOT_FINALIZED": 409,
            "PAYMENT_NOT_PAID": 409,
            "STOCK_NOT_FINALIZED": 409,
        }.get(error.code, 400)

    def _record_rejection(
        self,
        *,
        action: str,
        result: str,
        order_id: int | None,
        actor_type: str,
        actor_id: str,
        request_id: str,
    ) -> None:
        try:
            self.repository.record_rejected_action(
                action=action,
                result=result,
                order_id=order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=request_id,
            )
        except sqlite3.Error as error:
            logger.exception("Could not persist rejected invoice action")
            raise InvoiceDatabaseError() from error

    def issue_or_get_invoice(
        self,
        *,
        order_id: int,
        payment_id: int,
        simulated_reference: str,
        payment_idempotency_key: UUID,
        actor_type: str = "customer_web",
        actor_id: str = "web",
        request_id: str | None = None,
    ) -> InvoiceMetadataOutput:
        req_id = request_id or f"req_{uuid4().hex}"
        now = self._now()
        expires_at = (now + timedelta(seconds=self.token_ttl_seconds)).isoformat()
        access_token = token_urlsafe(32)
        try:
            metadata = self.repository.issue_or_get_invoice(
                order_id=order_id,
                payment_id=payment_id,
                simulated_reference=simulated_reference,
                payment_idempotency_key=payment_idempotency_key,
                access_token_hash=self._token_hash(access_token),
                token_expires_at=expires_at,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=req_id,
                now=now.isoformat(),
            )
            self._trace().emit_business_event(
                event_type="invoice.generated",
                entity_type="invoice",
                entity_id=metadata.invoice_id,
                payload={
                    "invoice_id": metadata.invoice_id,
                    "invoice_number": metadata.invoice_number,
                    "order_id": metadata.order_id,
                    "total_paise": metadata.total_paise,
                },
            )
            return metadata.model_copy(update={"invoice_access_token": access_token})
        except InvoiceRepositoryError as error:
            self._record_rejection(
                action="issue_invoice",
                result=error.code,
                order_id=order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=req_id,
            )
            raise InvoiceServiceError(
                error.code, str(error), self._status_code(error)
            ) from error
        except sqlite3.Error as error:
            logger.exception("Invoice issuance database failure")
            raise InvoiceDatabaseError() from error

    def download_invoice_pdf(
        self,
        *,
        order_id: int,
        access_token: str | None,
        actor_type: str = "customer_web",
        actor_id: str = "web",
        request_id: str | None = None,
    ) -> tuple[bytes, str]:
        req_id = request_id or f"req_{uuid4().hex}"
        if not access_token or not access_token.strip():
            self._record_rejection(
                action="download_invoice",
                result="UNAUTHORIZED",
                order_id=order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=req_id,
            )
            raise InvoiceServiceError(
                "UNAUTHORIZED",
                "Authentication token is required to download this invoice.",
                401,
            )

        try:
            record = self.repository.authorize_and_load_for_pdf(
                order_id=order_id,
                access_token_hash=self._token_hash(access_token.strip()),
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=req_id,
                now=self._now().isoformat(),
            )
        except InvoiceRepositoryError as error:
            self._record_rejection(
                action="download_invoice",
                result=error.code,
                order_id=order_id,
                actor_type=actor_type,
                actor_id=actor_id,
                request_id=req_id,
            )
            raise InvoiceServiceError(
                error.code, str(error), self._status_code(error)
            ) from error
        except sqlite3.Error as error:
            logger.exception("Invoice load database failure")
            raise InvoiceDatabaseError() from error

        try:
            pdf_bytes = render_invoice_pdf(record)
        except Exception as error:
            logger.exception("ReportLab PDF rendering failed for order %s", order_id)
            raise InvoicePdfGenerationError() from error

        return pdf_bytes, self.safe_filename(record.invoice_number)
