from collections.abc import Callable
import logging
import sqlite3
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Path as ApiPath, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from apps.api.auth_api import require_owner_session
from apps.mcp_server.system.auth_service import AuthService
from apps.mcp_server.system.business_summary_service import BusinessSummaryService
from apps.mcp_server.system.dashboard_repository import DashboardRepository
from apps.mcp_server.system.supplier_approval_repository import (
    SupplierApprovalError,
    SupplierApprovalRepository,
)
from apps.mcp_server.system.udhaar_repository import UdhaarError, UdhaarRepository

logger = logging.getLogger(__name__)

OrderStatusQuery = Literal["draft", "confirmed", "paid", "cancelled"]
PaymentStatusQuery = Literal["PENDING", "PAID_SIMULATED", "PAYMENT_FAILED", "EXPIRED"]
AuditEntityQuery = Literal[
    "simulated_payment",
    "order",
    "invoice",
    "owner_auth",
    "supplier_reorder",
    "udhaar_customer",
    "udhaar_ledger_entry",
]


class CreateReorderDraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: int = Field(strict=True, gt=0)
    supplier_name: str = Field(min_length=1, max_length=120)
    recommended_qty: int = Field(strict=True, gt=0, le=1_000_000)
    estimated_unit_cost_paise: int = Field(strict=True, ge=0, le=9_007_199_254_740_991)
    idempotency_key: str = Field(min_length=8, max_length=128)
    notes: str = Field(default="", max_length=300)
    ttl_hours: int = Field(default=48, strict=True, ge=1, le=720)


class DecideReorderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    decision_note: str = Field(default="", max_length=300)


class CreateUdhaarCustomerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=32)
    credit_limit_paise: int = Field(strict=True, ge=0, le=9_007_199_254_740_991)
    notes: str = Field(default="", max_length=300)


class RecordUdhaarCreditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: int = Field(strict=True, gt=0)
    amount_paise: int = Field(strict=True, gt=0, le=9_007_199_254_740_991)
    due_date: str | None = Field(default=None, max_length=32)
    order_id: int | None = Field(default=None, strict=True, gt=0)
    idempotency_key: str = Field(min_length=8, max_length=128)
    notes: str = Field(default="", max_length=300)


class RecordUdhaarRepaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: int = Field(strict=True, gt=0)
    amount_paise: int = Field(strict=True, gt=0, le=9_007_199_254_740_991)
    repayment_method: str = Field(default="cash", min_length=1, max_length=32)
    order_id: int | None = Field(default=None, strict=True, gt=0)
    idempotency_key: str = Field(min_length=8, max_length=128)
    notes: str = Field(default="", max_length=300)


def create_dashboard_router(
    get_dashboard_repo: Callable[[], DashboardRepository],
    get_auth_service: Callable[[], AuthService],
) -> APIRouter:
    router = APIRouter(prefix="/dashboard")

    def _db_error() -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "DASHBOARD_DATABASE_UNAVAILABLE",
                    "message": "The local database is unavailable. Retry shortly.",
                }
            },
        )

    def _domain_error(code: str, message: str, status_code: int) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={"error": {"code": code, "message": message}},
        )

    def _approvals_repo() -> SupplierApprovalRepository:
        return SupplierApprovalRepository(database_path=get_dashboard_repo().database_path)

    def _udhaar_repo() -> UdhaarRepository:
        return UdhaarRepository(database_path=get_dashboard_repo().database_path)

    def _summary_service() -> BusinessSummaryService:
        return BusinessSummaryService(database_path=get_dashboard_repo().database_path)

    @router.get("/summary")
    async def get_dashboard_summary(request: Request):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            return get_dashboard_repo().get_summary()
        except sqlite3.Error:
            logger.exception("Dashboard summary query failed")
            return _db_error()

    @router.get("/orders")
    async def list_dashboard_orders(
        request: Request,
        status: OrderStatusQuery | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100_000),
    ):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            return get_dashboard_repo().list_orders(
                status=status, limit=limit, offset=offset
            )
        except sqlite3.Error:
            logger.exception("Dashboard orders query failed")
            return _db_error()

    @router.get("/billing")
    async def list_dashboard_billing(
        request: Request,
        status: PaymentStatusQuery | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100_000),
    ):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            return get_dashboard_repo().list_billing(
                status=status, limit=limit, offset=offset
            )
        except sqlite3.Error:
            logger.exception("Dashboard billing query failed")
            return _db_error()

    @router.get("/audit")
    async def list_dashboard_audit(
        request: Request,
        entity_type: AuditEntityQuery | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100_000),
    ):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            return get_dashboard_repo().list_audit_events(
                entity_type=entity_type, limit=limit, offset=offset
            )
        except sqlite3.Error:
            logger.exception("Dashboard audit query failed")
            return _db_error()

    # F12: Supplier Reorder & Approvals
    @router.get("/approvals")
    async def list_supplier_approvals(
        request: Request,
        status: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            repo = _approvals_repo()
            reorders = repo.list_reorders(
                status=status,
                limit=limit,
                request_id=getattr(request.state, "request_id", f"req_{uuid4().hex}"),
            )
            recommendations = repo.list_recommendations()
            return {
                "recommendations": recommendations,
                "reorders": reorders,
                "total": len(reorders),
            }
        except sqlite3.Error:
            logger.exception("Dashboard approvals query failed")
            return _db_error()

    @router.post("/approvals", status_code=201)
    async def create_supplier_reorder_draft(
        request: Request, body: CreateReorderDraftInput
    ):
        session = require_owner_session(request, get_auth_service(), require_csrf=True)
        try:
            return _approvals_repo().create_draft(
                product_id=body.product_id,
                supplier_name=body.supplier_name,
                recommended_qty=body.recommended_qty,
                estimated_unit_cost_paise=body.estimated_unit_cost_paise,
                idempotency_key=body.idempotency_key,
                actor_id=str(session["username"]),
                notes=body.notes,
                ttl_hours=body.ttl_hours,
                request_id=getattr(request.state, "request_id", f"req_{uuid4().hex}"),
            )
        except SupplierApprovalError as err:
            return _domain_error(err.code, str(err), err.status_code)
        except sqlite3.Error:
            logger.exception("Create supplier reorder draft failed")
            return _db_error()

    @router.post("/approvals/{reorder_id}/decide")
    async def decide_supplier_reorder(
        request: Request,
        body: DecideReorderInput,
        reorder_id: int = ApiPath(gt=0),
    ):
        session = require_owner_session(request, get_auth_service(), require_csrf=True)
        try:
            return _approvals_repo().decide_reorder(
                reorder_id=reorder_id,
                decision=body.decision,
                decided_by=str(session["username"]),
                decision_note=body.decision_note,
                request_id=getattr(request.state, "request_id", f"req_{uuid4().hex}"),
            )
        except SupplierApprovalError as err:
            return _domain_error(err.code, str(err), err.status_code)
        except sqlite3.Error:
            logger.exception("Decide supplier reorder failed")
            return _db_error()

    # F13: Customer Udhaar & Credit Ledger
    @router.get("/customers")
    async def list_udhaar_customers(
        request: Request, overdue_only: bool = Query(default=False)
    ):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            customers = _udhaar_repo().list_customers(overdue_only=overdue_only)
            return {"customers": customers, "total": len(customers)}
        except sqlite3.Error:
            logger.exception("Dashboard customers query failed")
            return _db_error()

    @router.post("/customers", status_code=201)
    async def create_udhaar_customer(
        request: Request, body: CreateUdhaarCustomerInput
    ):
        session = require_owner_session(request, get_auth_service(), require_csrf=True)
        try:
            return _udhaar_repo().create_customer(
                name=body.name,
                phone=body.phone,
                credit_limit_paise=body.credit_limit_paise,
                notes=body.notes,
                actor_id=str(session["username"]),
                request_id=getattr(request.state, "request_id", f"req_{uuid4().hex}"),
            )
        except UdhaarError as err:
            return _domain_error(err.code, str(err), err.status_code)
        except sqlite3.Error:
            logger.exception("Create udhaar customer failed")
            return _db_error()

    @router.get("/ledger")
    async def list_udhaar_ledger(
        request: Request,
        customer_id: int | None = Query(default=None, gt=0),
        limit: int = Query(default=100, ge=1, le=300),
    ):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            entries = _udhaar_repo().list_ledger_entries(
                customer_id=customer_id, limit=limit
            )
            return {"entries": entries, "total": len(entries)}
        except sqlite3.Error:
            logger.exception("Dashboard ledger query failed")
            return _db_error()

    @router.post("/ledger/credit", status_code=201)
    async def record_udhaar_credit(
        request: Request, body: RecordUdhaarCreditInput
    ):
        session = require_owner_session(request, get_auth_service(), require_csrf=True)
        try:
            return _udhaar_repo().record_credit_entry(
                customer_id=body.customer_id,
                amount_paise=body.amount_paise,
                due_date=body.due_date,
                order_id=body.order_id,
                idempotency_key=body.idempotency_key,
                approved_by=str(session["username"]),
                notes=body.notes,
                request_id=getattr(request.state, "request_id", f"req_{uuid4().hex}"),
            )
        except UdhaarError as err:
            return _domain_error(err.code, str(err), err.status_code)
        except sqlite3.Error:
            logger.exception("Record udhaar credit failed")
            return _db_error()

    @router.post("/ledger/repayment", status_code=201)
    async def record_udhaar_repayment(
        request: Request, body: RecordUdhaarRepaymentInput
    ):
        session = require_owner_session(request, get_auth_service(), require_csrf=True)
        try:
            return _udhaar_repo().record_repayment(
                customer_id=body.customer_id,
                amount_paise=body.amount_paise,
                repayment_method=body.repayment_method,
                order_id=body.order_id,
                idempotency_key=body.idempotency_key,
                approved_by=str(session["username"]),
                notes=body.notes,
                request_id=getattr(request.state, "request_id", f"req_{uuid4().hex}"),
            )
        except UdhaarError as err:
            return _domain_error(err.code, str(err), err.status_code)
        except sqlite3.Error:
            logger.exception("Record udhaar repayment failed")
            return _db_error()

    # F14: Daily Business Summary & Business Intelligence
    @router.get("/business-summary")
    async def get_business_summary(request: Request):
        require_owner_session(request, get_auth_service(), require_csrf=False)
        try:
            return _summary_service().get_business_summary()
        except sqlite3.Error:
            logger.exception("Business summary query failed")
            return _db_error()

    @router.post("/business-summary/explain")
    async def explain_business_summary(request: Request):
        require_owner_session(request, get_auth_service(), require_csrf=True)
        try:
            svc = _summary_service()
            summary = svc.get_business_summary()
            explanation = svc.explain_summary(summary)
            return {"summary": summary, "explanation": explanation}
        except sqlite3.Error:
            logger.exception("Business summary explain failed")
            return _db_error()

    return router
