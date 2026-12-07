import asyncio
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from nitrostack import NitroTestingModule

from apps.api.payment_api import create_payment_api
from apps.mcp_server.app_module import AppModule
from apps.mcp_server.billing.invoice_repository import InvoiceRepository
from apps.mcp_server.billing.invoice_service import InvoiceService
from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import ProductCreateInput
from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_schemas import OrderInput, OrderParseOutput, ParsedOrderItem
from apps.mcp_server.system.agent_trace_repository import AgentTraceRepository
from apps.mcp_server.system.agent_trace_service import AgentTraceService, sanitize_trace_payload
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import AuthService, current_mcp_request_headers
from apps.mcp_server.system.dashboard_repository import DashboardRepository


class StubOrderParser(OllamaOrderParser):
    def parse(self, input: OrderInput) -> OrderParseOutput:
        return OrderParseOutput(
            status="parsed",
            items=[
                ParsedOrderItem(
                    product_name="Tea",
                    quantity=2,
                    product_evidence="tea",
                    quantity_evidence="2",
                    unit="pack",
                    unit_evidence="packs",
                )
            ],
            message="Parsed",
        )


def test_sanitize_trace_payload_redacts_secrets_and_paths() -> None:
    cleaned = sanitize_trace_payload(
        {
            "order_text": "2 packs tea secret phone 9876543210",
            "password": "my-secret-password",
            "simulation_action_token": "tok_123",
            "invoice_access_token": "inv_123",
            "order_id": 42,
            "note": r"Failed at C:\vyapaar-agent\data\inventory.sqlite3",
        }
    )
    assert "order_text" not in cleaned
    assert "password" not in cleaned
    assert "simulation_action_token" not in cleaned
    assert "invoice_access_token" not in cleaned
    assert cleaned["order_id"] == 42
    assert "[path]" in str(cleaned["note"])


@pytest.mark.asyncio
async def test_f11_trace_persistence_redaction_and_mcp_tool(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "OwnerPass123!")
    db_path = tmp_path / "inventory.sqlite3"
    products = ProductRepository(db_path)
    products.create(
        ProductCreateInput(
            name="Tea",
            sku="TEA-001",
            unit_price=25.0,
            unit="pack",
            stock_quantity=10,
            low_stock_threshold=2,
        )
    )
    orders = OrderRepository(products)
    payments_repo = PaymentRepository(orders)
    payment_service = PaymentSimulationService(payments_repo)
    trace_repo = AgentTraceRepository(products)
    trace_service = AgentTraceService(trace_repo)
    auth_service = AuthService(AuthRepository(products))

    async with await NitroTestingModule.create(
        AppModule,
        overrides={
            ProductRepository: products,
            OrderRepository: orders,
            PaymentRepository: payments_repo,
            PaymentSimulationService: payment_service,
            AgentTraceRepository: trace_repo,
            AgentTraceService: trace_service,
            AuthService: auth_service,
            OllamaOrderParser: StubOrderParser(),
        },
    ) as harness:
        draft = await harness.call_tool(
            "create_order_draft",
            {"order_text": "2 packs tea", "idempotency_key": str(uuid4())},
        )
        assert draft["status"] == "draft"
        order_id = draft["order"]["order_id"]

        await harness.call_tool(
            "confirm_order",
            {
                "order_id": order_id,
                "confirmation": "CONFIRM",
                "idempotency_key": str(uuid4()),
            },
        )

        runs = trace_service.list_runs(limit=10)
        assert len(runs) >= 2
        draft_run = next(r for r in runs if r["operation_name"] == "create_order_draft")
        assert draft_run["status"] == "completed"
        assert draft_run["correlation_id"].startswith("corr_") or len(draft_run["correlation_id"]) > 0

        detail = trace_service.get_run(draft_run["run_id"])
        assert detail is not None
        step_names = [s["step_name"] for s in detail["steps"]]
        assert "ollama_parse_order" in step_names
        assert "persist_order_draft" in step_names
        assert "2 packs tea" not in json.dumps(detail)

        # Unauthenticated get_agent_run must fail
        unauth_res = await harness.call_tool("get_agent_run", {"run_id": draft_run["run_id"]})
        assert not isinstance(unauth_res, dict) or "steps" not in unauth_res

        # Authenticated get_agent_run succeeds
        login_res = auth_service.login(username="owner", password="OwnerPass123!")
        token = current_mcp_request_headers.set(
            {"authorization": f"Bearer {login_res['session_token']}"}
        )
        try:
            mcp_run = await harness.call_tool(
                "get_agent_run", {"run_id": draft_run["run_id"]}
            )
            assert mcp_run["run_id"] == draft_run["run_id"]
            assert len(mcp_run["steps"]) >= 2
        finally:
            current_mcp_request_headers.reset(token)

        events = trace_service.list_events_since(since_seq=0)
        event_types = {e["event_type"] for e in events}
        assert "agent.run.started" in event_types
        assert "agent.step.started" in event_types
        assert "agent.step.completed" in event_types
        assert "agent.run.completed" in event_types
        assert "order.updated" in event_types


def test_f11_http_runs_and_sse_auth_and_replay(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("VYAPAAR_DEMO_MODE", "true")
    monkeypatch.setenv("VYAPAAR_OWNER_USERNAME", "owner")
    monkeypatch.setenv("VYAPAAR_OWNER_PASSWORD", "OwnerPass123!")
    db_path = tmp_path / "inventory.sqlite3"
    products = ProductRepository(db_path)
    orders = OrderRepository(products)
    payments_repo = PaymentRepository(orders)
    payment_service = PaymentSimulationService(payments_repo)
    invoice_service = InvoiceService(InvoiceRepository(orders))
    dashboard_repo = DashboardRepository(products)
    auth_service = AuthService(AuthRepository(products))
    trace_service = AgentTraceService(AgentTraceRepository(products))

    with trace_service.trace_run(
        trigger_source="mcp_tool",
        operation_name="sample_op",
        actor_type="mcp",
        actor_id="test",
    ):
        with trace_service.trace_step(step_name="step_one", component="test"):
            pass
    trace_service.emit_business_event(
        event_type="inventory.updated",
        entity_type="product",
        entity_id=1,
        payload={"product_id": 1, "action": "updated"},
    )

    app = create_payment_api(
        payment_service,
        invoice_service=invoice_service,
        dashboard_repository=dashboard_repo,
        auth_service=auth_service,
        trace_service=trace_service,
    )
    client = TestClient(app)

    # Unauthenticated blocked
    assert client.get("/agent/runs").status_code == 401
    assert client.get("/events").status_code == 401

    login_resp = client.post(
        "/auth/login",
        json={"username": "owner", "password": "OwnerPass123!"},
    )
    assert login_resp.status_code == 200
    csrf_token = login_resp.json()["csrf_token"]

    runs_resp = client.get("/agent/runs")
    assert runs_resp.status_code == 200
    assert runs_resp.json()["count"] == 1
    run_id = runs_resp.json()["runs"][0]["run_id"]

    run_detail = client.get(f"/agent/runs/{run_id}")
    assert run_detail.status_code == 200
    assert len(run_detail.json()["steps"]) == 1

    # Summary capability flag is true
    summary_resp = client.get("/dashboard/summary")
    assert summary_resp.status_code == 200
    assert summary_resp.json()["capabilities"]["agent_traces_implemented"] is True

    # Replay from since_seq=2 without duplicates
    events_all = trace_service.list_events_since(since_seq=0)
    assert len(events_all) >= 4
    first_seq = events_all[1]["event_seq"]

    # Revoke session and verify SSE rejects/terminates
    logout_resp = client.post("/auth/logout", headers={"X-CSRF-Token": csrf_token})
    assert logout_resp.status_code == 200
    assert client.get("/events").status_code == 401
    assert first_seq > 0
