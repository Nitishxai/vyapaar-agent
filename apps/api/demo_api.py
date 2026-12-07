from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Path as ApiPath, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from apps.api.auth_api import _is_secure_cookie
from apps.mcp_server.billing.invoice_service import InvoiceServiceError
from apps.mcp_server.billing.payment_service import PaymentSimulationError
from apps.mcp_server.system.supplier_approval_repository import SupplierApprovalError
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput, ProductUpdateInput
from apps.mcp_server.system.demo_service import (
    DEMO_CSRF_COOKIE_NAME,
    DEMO_SESSION_COOKIE_NAME,
    DemoError,
    DemoWorkspaceService,
)
from apps.mcp_server.system.udhaar_repository import UdhaarError


class DemoOrderItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: int = Field(strict=True, gt=0)
    quantity: int = Field(strict=True, gt=0, le=10_000)


class DemoCreateOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[DemoOrderItemInput] = Field(min_length=1, max_length=50)
    idempotency_key: str | None = Field(default=None, max_length=128)


class DemoUpdateCustomerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=32)
    credit_limit_paise: int | None = Field(default=None, strict=True, ge=0, le=9_007_199_254_740_991)
    notes: str | None = Field(default=None, max_length=300)


class DemoLedgerCreditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: int = Field(strict=True, gt=0)
    amount_paise: int = Field(strict=True, gt=0, le=9_007_199_254_740_991)
    due_date: str | None = Field(default=None, max_length=32)
    order_id: int | None = Field(default=None, strict=True, gt=0)
    idempotency_key: str = Field(min_length=8, max_length=128)
    notes: str = Field(default="", max_length=300)


class DemoLedgerRepaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: int = Field(strict=True, gt=0)
    amount_paise: int = Field(strict=True, gt=0, le=9_007_199_254_740_991)
    repayment_method: str = Field(default="cash", min_length=1, max_length=32)
    order_id: int | None = Field(default=None, strict=True, gt=0)
    idempotency_key: str = Field(min_length=8, max_length=128)
    notes: str = Field(default="", max_length=300)


class DemoApprovalDraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: int = Field(strict=True, gt=0)
    supplier_name: str = Field(min_length=1, max_length=120)
    recommended_qty: int = Field(strict=True, gt=0, le=1_000_000)
    estimated_unit_cost_paise: int = Field(strict=True, ge=0, le=9_007_199_254_740_991)
    idempotency_key: str = Field(min_length=8, max_length=128)
    notes: str = Field(default="", max_length=300)


class DemoApprovalDecideInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    decision_note: str = Field(default="", max_length=300)


class DemoChatDraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_text: str = Field(min_length=1, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class DemoCreateCustomerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=32)
    credit_limit_paise: int = Field(strict=True, ge=0, le=9_007_199_254_740_991)
    notes: str = Field(default="", max_length=300)


class DemoCreatePaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: int = Field(strict=True, gt=0)


class DemoCompletePaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: int = Field(strict=True, gt=0)
    action: Literal["success", "failure"]
    simulation_action_token: str = Field(min_length=16, max_length=128)


class DemoProductPatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    sku: str | None = Field(default=None, min_length=1, max_length=64)
    unit_price: float | None = Field(default=None, ge=0)
    stock_quantity: int | None = Field(default=None, ge=0)
    low_stock_threshold: int | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, min_length=1, max_length=32)
    category: str | None = Field(default=None, min_length=1, max_length=40)
    aliases: list[str] | None = Field(default=None, max_length=20)


def create_demo_router(
    get_demo_service: Callable[[], DemoWorkspaceService],
) -> APIRouter:
    router = APIRouter(prefix="/demo", tags=["demo"])

    def _error_response(code: str, message: str, status_code: int) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={"error": {"code": code, "message": message}},
        )

    def _require_demo(request: Request, *, require_csrf: bool) -> tuple[DemoWorkspaceService, dict[str, object]]:
        svc = get_demo_service()
        session = svc.verify_session(request.cookies.get(DEMO_SESSION_COOKIE_NAME))
        if require_csrf:
            svc.verify_csrf(session, request.headers.get("x-csrf-token"))
        return svc, session

    @router.post("/enter")
    async def enter_demo(request: Request) -> JSONResponse:
        svc = get_demo_service()
        res = svc.enter_demo()
        secure = _is_secure_cookie(request)
        response = JSONResponse(
            status_code=200,
            content={
                "authenticated": True,
                "mode": "demo",
                "banner": res["banner"],
                "expires_at": res["expires_at"],
                "csrf_token": res["csrf_token"],
            },
        )
        response.set_cookie(
            key=DEMO_SESSION_COOKIE_NAME,
            value=str(res["session_token"]),
            httponly=True,
            samesite="strict",
            secure=secure,
            path="/",
            max_age=svc.session_ttl_seconds,
        )
        response.set_cookie(
            key=DEMO_CSRF_COOKIE_NAME,
            value=str(res["csrf_token"]),
            httponly=False,
            samesite="strict",
            secure=secure,
            path="/",
            max_age=svc.session_ttl_seconds,
        )
        return response

    @router.get("/session")
    async def get_demo_session(request: Request) -> JSONResponse:
        try:
            svc, session = _require_demo(request, require_csrf=False)
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)
        return JSONResponse(
            status_code=200,
            content={
                "authenticated": True,
                "mode": "demo",
                "banner": "DEMO WORKSPACE — SAMPLE DATA",
                "expires_at": str(session["expires_at"]),
                "csrf_token": request.cookies.get(DEMO_CSRF_COOKIE_NAME, ""),
            },
        )

    @router.post("/exit")
    async def exit_demo(request: Request) -> JSONResponse:
        svc = get_demo_service()
        try:
            svc.exit_demo(
                request.cookies.get(DEMO_SESSION_COOKIE_NAME),
                request.headers.get("x-csrf-token"),
            )
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)
        response = JSONResponse(status_code=200, content={"exited": True})
        response.delete_cookie(DEMO_SESSION_COOKIE_NAME, path="/")
        response.delete_cookie(DEMO_CSRF_COOKIE_NAME, path="/")
        return response

    @router.post("/reset")
    async def reset_demo(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            return JSONResponse(status_code=200, content=svc.reset_workspace())
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/summary")
    async def get_demo_summary(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            return JSONResponse(status_code=200, content=svc.get_summary())
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/products")
    async def list_demo_products(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            items = [p.model_dump(mode="json") for p in svc.list_products()]
            return JSONResponse(status_code=200, content={"products": items, "count": len(items)})
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/products", status_code=201)
    async def create_demo_product(request: Request, body: ProductCreateInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            created = svc.create_product(body)
            return JSONResponse(status_code=201, content=created.model_dump(mode="json"))
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.patch("/products/{product_id}")
    async def update_demo_product(
        request: Request,
        body: DemoProductPatchInput,
        product_id: int = ApiPath(gt=0),
    ) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            patch = ProductUpdateInput(
                product_id=product_id,
                **body.model_dump(exclude_none=True),
            )
            updated = svc.update_product(product_id, patch)
            return JSONResponse(status_code=200, content=updated.model_dump(mode="json"))
        except (DemoError, ValueError) as err:
            code = err.code if isinstance(err, DemoError) else "DEMO_PRODUCT_ERROR"
            status = err.status_code if isinstance(err, DemoError) else 400
            return _error_response(code, str(err), status)

    @router.delete("/products/{product_id}")
    async def delete_demo_product(
        request: Request, product_id: int = ApiPath(gt=0)
    ) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            return JSONResponse(status_code=200, content=svc.delete_product(product_id))
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/customers")
    async def list_demo_customers(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            customers = svc.list_customers()
            return JSONResponse(status_code=200, content={"customers": customers, "total": len(customers)})
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/customers", status_code=201)
    async def create_demo_customer(request: Request, body: DemoCreateCustomerInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            created = svc.create_customer(
                name=body.name,
                phone=body.phone,
                credit_limit_paise=body.credit_limit_paise,
                notes=body.notes,
            )
            return JSONResponse(status_code=201, content=created)
        except (DemoError, UdhaarError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/orders")
    async def list_demo_orders(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            orders = svc.list_orders()
            return JSONResponse(status_code=200, content={"orders": orders, "total": len(orders)})
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/orders", status_code=201)
    async def create_demo_order(request: Request, body: DemoCreateOrderInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            order = svc.create_and_confirm_order(
                items=[{"product_id": i.product_id, "quantity": i.quantity} for i in body.items],
                idempotency_key=body.idempotency_key,
            )
            return JSONResponse(status_code=201, content=order)
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/payments/simulated", status_code=201)
    async def create_demo_payment(request: Request, body: DemoCreatePaymentInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            pay = svc.create_simulated_payment(order_id=body.order_id)
            data = pay.model_dump(mode="json")
            data["simulation_label"] = "SIMULATED DEMO PAYMENT — NO REAL MONEY"
            return JSONResponse(status_code=201, content=data)
        except (DemoError, PaymentSimulationError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/payments/simulated/{payment_id}/complete")
    async def complete_demo_payment(
        request: Request,
        body: DemoCompletePaymentInput,
        payment_id: int = ApiPath(gt=0),
    ) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            data = svc.complete_simulated_payment(
                payment_id=payment_id,
                order_id=body.order_id,
                action=body.action,
                simulation_action_token=body.simulation_action_token,
            )
            return JSONResponse(status_code=200, content=data)
        except (DemoError, PaymentSimulationError) as err:
            return _error_response(err.code, str(err), err.status_code)


    @router.patch("/customers/{customer_id}")
    async def update_demo_customer(
        request: Request,
        body: DemoUpdateCustomerInput,
        customer_id: int = ApiPath(gt=0),
    ) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            updated = svc.update_customer(
                customer_id=customer_id,
                name=body.name,
                phone=body.phone,
                credit_limit_paise=body.credit_limit_paise,
                notes=body.notes,
            )
            return JSONResponse(status_code=200, content=updated)
        except (DemoError, UdhaarError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/orders/{order_id}/cancel")
    async def cancel_demo_order(
        request: Request, order_id: int = ApiPath(gt=0)
    ) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            return JSONResponse(status_code=200, content=svc.cancel_order(order_id=order_id))
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/billing")
    async def list_demo_billing(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            payments = svc.list_billing()
            return JSONResponse(status_code=200, content={"payments": payments, "total": len(payments)})
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/orders/{order_id}/invoice/pdf")
    async def download_demo_invoice(
        request: Request, order_id: int = ApiPath(gt=0)
    ) -> Response:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            pdf_bytes, filename = svc.download_invoice_pdf(order_id=order_id)
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        except (DemoError, InvoiceServiceError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/ledger")
    async def list_demo_ledger(request: Request, customer_id: int | None = None) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            entries = svc.list_ledger(customer_id=customer_id)
            return JSONResponse(status_code=200, content={"entries": entries, "total": len(entries)})
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/ledger/credit", status_code=201)
    async def record_demo_credit(request: Request, body: DemoLedgerCreditInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            entry = svc.record_credit(
                customer_id=body.customer_id,
                amount_paise=body.amount_paise,
                due_date=body.due_date,
                order_id=body.order_id,
                idempotency_key=body.idempotency_key,
                notes=body.notes,
            )
            return JSONResponse(status_code=201, content=entry)
        except (DemoError, UdhaarError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/ledger/repayment", status_code=201)
    async def record_demo_repayment(request: Request, body: DemoLedgerRepaymentInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            entry = svc.record_repayment(
                customer_id=body.customer_id,
                amount_paise=body.amount_paise,
                repayment_method=body.repayment_method,
                order_id=body.order_id,
                idempotency_key=body.idempotency_key,
                notes=body.notes,
            )
            return JSONResponse(status_code=201, content=entry)
        except (DemoError, UdhaarError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/approvals")
    async def list_demo_approvals(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            return JSONResponse(status_code=200, content=svc.list_approvals())
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/approvals", status_code=201)
    async def create_demo_approval(request: Request, body: DemoApprovalDraftInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            draft = svc.create_approval_draft(
                product_id=body.product_id,
                supplier_name=body.supplier_name,
                recommended_qty=body.recommended_qty,
                estimated_unit_cost_paise=body.estimated_unit_cost_paise,
                idempotency_key=body.idempotency_key,
                notes=body.notes,
            )
            return JSONResponse(status_code=201, content=draft)
        except (DemoError, SupplierApprovalError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/approvals/{reorder_id}/decide")
    async def decide_demo_approval(
        request: Request,
        body: DemoApprovalDecideInput,
        reorder_id: int = ApiPath(gt=0),
    ) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            res = svc.decide_approval(
                reorder_id=reorder_id,
                decision=body.decision,
                decision_note=body.decision_note,
            )
            return JSONResponse(status_code=200, content=res)
        except (DemoError, SupplierApprovalError) as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/agent/runs")
    async def list_demo_agent_runs(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            runs = svc.list_agent_runs()
            return JSONResponse(status_code=200, content={"runs": runs, "count": len(runs)})
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/agent/runs/{run_id}")
    async def get_demo_agent_run(request: Request, run_id: str) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            return JSONResponse(status_code=200, content=svc.get_agent_run(run_id))
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.get("/audit")
    async def list_demo_audit(request: Request) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=False)
            events = svc.list_audit_events()
            return JSONResponse(status_code=200, content={"events": events, "total": len(events)})
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/chat/draft")
    async def create_demo_chat_draft(request: Request, body: DemoChatDraftInput) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            return JSONResponse(
                status_code=200,
                content=svc.parse_and_draft_chat(
                    order_text=body.order_text,
                    idempotency_key=body.idempotency_key,
                ),
            )
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    @router.post("/chat/orders/{order_id}/confirm")
    async def confirm_demo_chat_order(
        request: Request, order_id: int = ApiPath(gt=0)
    ) -> JSONResponse:
        try:
            svc, _ = _require_demo(request, require_csrf=True)
            return JSONResponse(
                status_code=200,
                content=svc.confirm_chat_order(order_id=order_id),
            )
        except DemoError as err:
            return _error_response(err.code, str(err), err.status_code)

    return router
