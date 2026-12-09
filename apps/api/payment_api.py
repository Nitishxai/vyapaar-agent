from collections.abc import Callable
from uuid import uuid4

from fastapi import FastAPI, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from apps.api.agent_api import create_agent_router
from apps.api.auth_api import create_auth_router
from apps.api.dashboard_api import create_dashboard_router
from apps.api.demo_api import create_demo_router
from apps.api.invoice_api import create_invoice_router
from apps.mcp_server.billing.invoice_repository import InvoiceRepository
from apps.mcp_server.billing.invoice_service import (
    InvoiceService,
    InvoiceServiceError,
)
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_schemas import (
    CompleteSimulatedPaymentInput,
    CreateSimulatedPaymentInput,
    PaymentSessionOutput,
)
from apps.mcp_server.billing.payment_service import (
    PaymentSimulationError,
    PaymentSimulationService,
)
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.system.agent_trace_repository import AgentTraceRepository
from apps.mcp_server.system.agent_trace_service import AgentTraceService
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import AuthError, AuthService
from apps.mcp_server.system.dashboard_repository import DashboardRepository
from apps.mcp_server.system.demo_service import DemoWorkspaceService


def create_payment_api(
    payment_service: PaymentSimulationService | None = None,
    *,
    service_factory: Callable[[], PaymentSimulationService] | None = None,
    invoice_service: InvoiceService | None = None,
    invoice_service_factory: Callable[[], InvoiceService] | None = None,
    dashboard_repository: DashboardRepository | None = None,
    dashboard_repository_factory: Callable[[], DashboardRepository] | None = None,
    auth_service: AuthService | None = None,
    auth_service_factory: Callable[[], AuthService] | None = None,
    trace_service: AgentTraceService | None = None,
    trace_service_factory: Callable[[], AgentTraceService] | None = None,
    demo_service: DemoWorkspaceService | None = None,
    demo_service_factory: Callable[[], DemoWorkspaceService] | None = None,
) -> FastAPI:
    app = FastAPI(title="Vyapaar Agent Payments", docs_url=None, redoc_url=None)
    app.state.payment_service = payment_service
    app.state.payment_service_factory = service_factory or _build_default_service
    app.state.invoice_service = invoice_service
    app.state.invoice_service_factory = (
        invoice_service_factory or _build_default_invoice_service
    )
    app.state.dashboard_repository = dashboard_repository
    app.state.dashboard_repository_factory = (
        dashboard_repository_factory or _build_default_dashboard_repository
    )
    app.state.auth_service = auth_service
    app.state.auth_service_factory = auth_service_factory or _build_default_auth_service

    @app.middleware("http")
    async def assign_request_id(request: Request, call_next):
        request_id = f"req_{uuid4().hex}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    def get_service() -> PaymentSimulationService:
        service = app.state.payment_service
        if service is None:
            service = app.state.payment_service_factory()
            app.state.payment_service = service
        return service

    def get_invoice_service() -> InvoiceService:
        service = app.state.invoice_service
        if service is None:
            service = app.state.invoice_service_factory()
            app.state.invoice_service = service
        return service

    def get_dashboard_repository() -> DashboardRepository:
        repo = app.state.dashboard_repository
        if repo is None:
            repo = app.state.dashboard_repository_factory()
            app.state.dashboard_repository = repo
        return repo

    def get_auth_service() -> AuthService:
        service = app.state.auth_service
        if service is None:
            service = app.state.auth_service_factory()
            app.state.auth_service = service
        return service

    @app.exception_handler(PaymentSimulationError)
    async def payment_error_handler(
        request: Request, error: PaymentSimulationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=error.status_code,
            content={
                "error": {
                    "code": error.code,
                    "message": str(error),
                    "request_id": request.state.request_id,
                }
            },
        )

    @app.exception_handler(AuthError)
    async def auth_error_handler(request: Request, error: AuthError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status_code,
            content={
                "error": {
                    "code": error.code,
                    "message": str(error),
                    "request_id": request.state.request_id,
                }
            },
        )

    @app.exception_handler(InvoiceServiceError)
    async def invoice_error_handler(
        request: Request, error: InvoiceServiceError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=error.status_code,
            content={
                "error": {
                    "code": error.code,
                    "message": str(error),
                    "request_id": request.state.request_id,
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def request_validation_error_handler(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        del error
        service = get_service()
        service.record_rejected_action(
            action="request_validation",
            result="INVALID_REQUEST",
            payment_id=None,
            order_id=None,
            actor_type="customer_web",
            actor_id="web",
            request_id=request.state.request_id,
        )
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": "The payment request is invalid.",
                    "request_id": request.state.request_id,
                }
            },
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "vyapaar-agent"}

    @app.post(
        "/payments/simulated",
        response_model=PaymentSessionOutput,
        status_code=201,
    )
    async def create_simulated_payment(
        body: CreateSimulatedPaymentInput, request: Request
    ) -> PaymentSessionOutput:
        return get_service().create_session(
            order_id=body.order_id,
            idempotency_key=body.idempotency_key,
            actor_type="customer_web",
            actor_id="web",
            request_id=request.state.request_id,
        )

    @app.get(
        "/payments/simulated/{payment_id}",
        response_model=PaymentSessionOutput,
    )
    async def get_simulated_payment(
        request: Request, payment_id: int = Path(gt=0)
    ) -> PaymentSessionOutput:
        return get_service().get_session(
            payment_id,
            actor_type="customer_web",
            actor_id="web",
            request_id=request.state.request_id,
        )

    @app.post(
        "/payments/simulated/{payment_id}/complete",
        response_model=PaymentSessionOutput,
    )
    async def complete_simulated_payment(
        request: Request,
        body: CompleteSimulatedPaymentInput,
        payment_id: int = Path(gt=0),
    ) -> PaymentSessionOutput:
        return get_service().complete_session(
            payment_id=payment_id,
            expected_order_id=body.order_id,
            action=body.action,
            simulation_action_token=body.simulation_action_token,
            actor_type="customer_web",
            actor_id="web",
            request_id=request.state.request_id,
        )

    app.include_router(create_invoice_router(get_invoice_service))
    app.include_router(create_auth_router(get_auth_service))
    def get_trace_service() -> AgentTraceService:
        if trace_service is not None:
            return trace_service
        if trace_service_factory is not None:
            return trace_service_factory()
        return _build_default_trace_service()

    app.include_router(create_dashboard_router(get_dashboard_repository, get_auth_service))
    def get_demo_service() -> DemoWorkspaceService:
        if demo_service is not None:
            return demo_service
        if demo_service_factory is not None:
            return demo_service_factory()
        if getattr(app.state, "demo_service", None) is None:
            app.state.demo_service = DemoWorkspaceService(
                real_database_path=get_dashboard_repository().database_path
            )
        return app.state.demo_service

    app.include_router(create_agent_router(get_trace_service, get_auth_service))
    app.include_router(create_demo_router(get_demo_service))
    return app


def _build_default_service() -> PaymentSimulationService:
    products = ProductRepository()
    orders = OrderRepository(products)
    return PaymentSimulationService(PaymentRepository(orders))


def _build_default_invoice_service() -> InvoiceService:
    products = ProductRepository()
    orders = OrderRepository(products)
    return InvoiceService(InvoiceRepository(orders))


def _build_default_dashboard_repository() -> DashboardRepository:
    return DashboardRepository(ProductRepository())


def _build_default_auth_service() -> AuthService:
    return AuthService(AuthRepository(ProductRepository()))


def _build_default_trace_service() -> AgentTraceService:
    return AgentTraceService(AgentTraceRepository(ProductRepository()))
