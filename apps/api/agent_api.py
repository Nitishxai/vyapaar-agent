import asyncio
import json
from collections.abc import AsyncGenerator, Callable

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from apps.api.auth_api import require_owner_session
from apps.mcp_server.system.agent_trace_service import AgentTraceService
from apps.mcp_server.system.auth_service import SESSION_COOKIE_NAME, AuthError, AuthService


def _format_sse_frame(event: dict[str, object]) -> str:
    event_seq = int(event["event_seq"])
    event_type = str(event["event_type"])
    payload = json.dumps(event, separators=(",", ":"))
    return f"id: {event_seq}\nevent: {event_type}\ndata: {payload}\n\n"


def _parse_since_seq(request: Request, since_seq: int | None) -> int:
    last_event_id = request.headers.get("last-event-id", "").strip()
    if last_event_id:
        try:
            return max(0, int(last_event_id))
        except ValueError:
            pass
    if since_seq is not None:
        return max(0, since_seq)
    return 0


def create_agent_router(
    get_trace_service: Callable[[], AgentTraceService],
    get_auth_service: Callable[[], AuthService],
) -> APIRouter:
    router = APIRouter(tags=["agent-trace"])

    @router.get("/agent/runs")
    async def list_agent_runs(
        request: Request,
        limit: int = Query(default=50, ge=1, le=200),
        status: str | None = Query(default=None),
    ) -> dict[str, object]:
        require_owner_session(request, get_auth_service(), require_csrf=False)
        runs = get_trace_service().list_runs(limit=limit, status=status)
        return {"runs": runs, "count": len(runs)}

    @router.get("/agent/runs/{run_id}")
    async def get_agent_run(request: Request, run_id: str) -> dict[str, object]:
        require_owner_session(request, get_auth_service(), require_csrf=False)
        run = get_trace_service().get_run(run_id.strip())
        if run is None:
            raise HTTPException(status_code=404, detail="Agent run not found.")
        return run

    @router.get("/events")
    async def stream_agent_events(
        request: Request,
        since_seq: int | None = Query(default=None, ge=0),
    ) -> StreamingResponse:
        auth_service = get_auth_service()
        require_owner_session(request, auth_service, require_csrf=False)
        session_token = request.cookies.get(SESSION_COOKIE_NAME)
        last_sent_seq = _parse_since_seq(request, since_seq)
        trace_service = get_trace_service()
        sub_id, queue = trace_service.subscribe()

        async def event_generator() -> AsyncGenerator[str, None]:
            nonlocal last_sent_seq
            try:
                # Replay persisted events from SQLite first so reconnects never miss steps
                backlog = trace_service.list_events_since(
                    since_seq=last_sent_seq, limit=500
                )
                for event in backlog:
                    seq = int(event["event_seq"])
                    if seq > last_sent_seq:
                        last_sent_seq = seq
                        yield _format_sse_frame(event)

                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        auth_service.verify_session(session_token)
                    except AuthError:
                        yield "event: auth.session_invalid\ndata: {}\n\n"
                        break

                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=1.5)
                    except asyncio.TimeoutError:
                        # Heartbeat keeps SSE alive and lets loop re-verify session validity
                        yield ": keepalive\n\n"
                        continue

                    seq = int(event["event_seq"])
                    if seq > last_sent_seq:
                        last_sent_seq = seq
                        yield _format_sse_frame(event)
            except asyncio.CancelledError:
                pass
            finally:
                trace_service.unsubscribe(sub_id)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
