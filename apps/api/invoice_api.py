from collections.abc import Callable

from fastapi import APIRouter, Header, Path, Request
from fastapi.responses import Response

from apps.mcp_server.billing.invoice_schemas import (
    InvoiceMetadataOutput,
    InvoiceRequestInput,
)
from apps.mcp_server.billing.invoice_service import InvoiceService


def _extract_token(
    authorization: str | None,
    x_invoice_token: str | None,
) -> str | None:
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    if x_invoice_token and x_invoice_token.strip():
        return x_invoice_token.strip()
    return None


def create_invoice_router(
    get_invoice_service: Callable[[], InvoiceService],
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/orders/{order_id}/invoice",
        response_model=InvoiceMetadataOutput,
    )
    async def issue_or_get_invoice(
        body: InvoiceRequestInput,
        request: Request,
        order_id: int = Path(gt=0),
    ) -> InvoiceMetadataOutput:
        return get_invoice_service().issue_or_get_invoice(
            order_id=order_id,
            payment_id=body.payment_id,
            simulated_reference=body.simulated_reference,
            payment_idempotency_key=body.payment_idempotency_key,
            actor_type="customer_web",
            actor_id="web",
            request_id=request.state.request_id,
        )

    @router.get("/orders/{order_id}/invoice/download")
    async def download_invoice_pdf(
        request: Request,
        order_id: int = Path(gt=0),
        authorization: str | None = Header(default=None),
        x_invoice_token: str | None = Header(default=None),
    ) -> Response:
        token = _extract_token(authorization, x_invoice_token)
        pdf_bytes, filename = get_invoice_service().download_invoice_pdf(
            order_id=order_id,
            access_token=token,
            actor_type="customer_web",
            actor_id="web",
            request_id=request.state.request_id,
        )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    return router
