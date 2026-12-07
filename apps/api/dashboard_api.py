from collections.abc import Callable
import logging
import sqlite3
from typing import Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from apps.api.auth_api import require_owner_session
from apps.mcp_server.system.auth_service import AuthService
from apps.mcp_server.system.dashboard_repository import DashboardRepository

logger = logging.getLogger(__name__)

OrderStatusQuery = Literal["draft", "confirmed", "paid", "cancelled"]
PaymentStatusQuery = Literal["PENDING", "PAID_SIMULATED", "PAYMENT_FAILED", "EXPIRED"]
AuditEntityQuery = Literal["simulated_payment", "order", "invoice", "owner_auth"]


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

    return router
