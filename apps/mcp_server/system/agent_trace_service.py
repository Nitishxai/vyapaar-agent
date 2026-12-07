import asyncio
import logging
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Lock
from typing import Generator
from uuid import uuid4

from nitrostack import injectable

from apps.mcp_server.system.agent_trace_repository import AgentTraceRepository

logger = logging.getLogger(__name__)

current_trace_run_id: ContextVar[str | None] = ContextVar(
    "current_trace_run_id", default=None
)
current_correlation_id: ContextVar[str | None] = ContextVar(
    "current_correlation_id", default=None
)

BLOCKED_TRACE_KEYS = frozenset(
    {
        "order_text",
        "raw_text",
        "customer_message",
        "message",
        "prompt",
        "password",
        "password_hash",
        "token",
        "csrf_token",
        "session_token",
        "simulation_action_token",
        "invoice_access_token",
        "authorization",
        "cookie",
        "secret",
        "phone",
        "email",
        "traceback",
        "stack",
    }
)

ALLOWED_BUSINESS_EVENTS = frozenset(
    {
        "order.updated",
        "inventory.updated",
        "payment.simulated",
        "invoice.generated",
    }
)


def sanitize_trace_payload(data: dict[str, object] | None) -> dict[str, object]:
    if not data:
        return {}
    cleaned: dict[str, object] = {}
    for key, value in data.items():
        lower_key = str(key).strip().lower()
        if lower_key in BLOCKED_TRACE_KEYS or any(
            secret_word in lower_key
            for secret_word in ("password", "token", "secret", "cookie", "authorization")
        ):
            continue
        if isinstance(value, (bool, int, float)) or value is None:
            cleaned[str(key)] = value
        elif isinstance(value, str):
            redacted = re.sub(r"[A-Za-z]:\\[^\s]+", "[path]", value)
            redacted = re.sub(r"/(?:home|Users|app|tmp|var)/[^\s]+", "[path]", redacted)
            cleaned[str(key)] = redacted[:160]
        elif isinstance(value, list):
            cleaned[str(key)] = len(value)
    return cleaned


def redact_error_summary(error: Exception) -> tuple[str, str]:
    error_code = getattr(error, "code", None)
    if not isinstance(error_code, str) or not error_code.strip():
        error_code = error.__class__.__name__
    raw_msg = str(error).splitlines()[0] if str(error) else error.__class__.__name__
    redacted = re.sub(r"[A-Za-z]:\\[^\s]+", "[path]", raw_msg)
    redacted = re.sub(r"/(?:home|Users|app|tmp|var)/[^\s]+", "[path]", redacted)
    return error_code[:64], redacted[:180]


class AgentTraceEventBus:
    def __init__(self) -> None:
        self._lock = Lock()
        self._subscribers: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, object]]]] = {}
        self._next_id = 1

    def subscribe(self) -> tuple[int, asyncio.Queue[dict[str, object]]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=256)
        with self._lock:
            sub_id = self._next_id
            self._next_id += 1
            self._subscribers[sub_id] = (loop, queue)
        return sub_id, queue

    def unsubscribe(self, sub_id: int) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)

    def publish(self, event: dict[str, object]) -> None:
        with self._lock:
            targets = list(self._subscribers.values())
        for loop, queue in targets:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(self._enqueue_nowait, queue, event)
            except RuntimeError:
                pass

    @staticmethod
    def _enqueue_nowait(
        queue: asyncio.Queue[dict[str, object]], event: dict[str, object]
    ) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            pass


_EVENT_BUSES: dict[Path, AgentTraceEventBus] = {}
_BUS_LOCK = Lock()


def get_event_bus(database_path: Path) -> AgentTraceEventBus:
    resolved = database_path.expanduser().resolve()
    with _BUS_LOCK:
        bus = _EVENT_BUSES.get(resolved)
        if bus is None:
            bus = AgentTraceEventBus()
            _EVENT_BUSES[resolved] = bus
        return bus


@injectable(deps=[AgentTraceRepository])
class AgentTraceService:
    def __init__(self, repository: AgentTraceRepository) -> None:
        self.repository = repository
        self.bus = get_event_bus(repository.database_path)

    @staticmethod
    def resolve_for_db(database_path: str | Path) -> "AgentTraceService":
        return AgentTraceService(AgentTraceRepository(database_path=database_path))

    @contextmanager
    def trace_run(
        self,
        *,
        trigger_source: str,
        operation_name: str,
        actor_type: str = "system",
        actor_id: str = "local",
        correlation_id: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> Generator[str, None, None]:
        existing_run = current_trace_run_id.get()
        if existing_run is not None:
            yield existing_run
            return

        run_id = f"run_{uuid4().hex}"
        corr_id = correlation_id or current_correlation_id.get() or f"corr_{uuid4().hex}"
        safe_meta = sanitize_trace_payload(metadata)
        _, start_event = self.repository.create_run(
            run_id=run_id,
            correlation_id=corr_id,
            trigger_source=trigger_source,
            operation_name=operation_name,
            actor_type=actor_type,
            actor_id=actor_id,
            payload={
                "run_id": run_id,
                "correlation_id": corr_id,
                "trigger_source": trigger_source,
                "operation_name": operation_name,
                "status": "running",
                **safe_meta,
            },
        )
        self.bus.publish(start_event)

        run_token = current_trace_run_id.set(run_id)
        corr_token = current_correlation_id.set(corr_id)
        t0 = time.monotonic()
        try:
            yield run_id
        except Exception as error:
            duration_ms = int((time.monotonic() - t0) * 1000)
            error_code, error_summary = redact_error_summary(error)
            _, end_event = self.repository.complete_run(
                run_id=run_id,
                status="failed",
                duration_ms=duration_ms,
                error_code=error_code,
                error_summary=error_summary,
                payload={
                    "run_id": run_id,
                    "correlation_id": corr_id,
                    "operation_name": operation_name,
                    "status": "failed",
                    "duration_ms": duration_ms,
                    "error_code": error_code,
                    "error_summary": error_summary,
                },
            )
            self.bus.publish(end_event)
            raise
        else:
            duration_ms = int((time.monotonic() - t0) * 1000)
            _, end_event = self.repository.complete_run(
                run_id=run_id,
                status="completed",
                duration_ms=duration_ms,
                payload={
                    "run_id": run_id,
                    "correlation_id": corr_id,
                    "operation_name": operation_name,
                    "status": "completed",
                    "duration_ms": duration_ms,
                },
            )
            self.bus.publish(end_event)
        finally:
            current_trace_run_id.reset(run_token)
            current_correlation_id.reset(corr_token)

    @contextmanager
    def trace_step(
        self,
        *,
        step_name: str,
        component: str,
        summary: dict[str, object] | None = None,
    ) -> Generator[dict[str, object], None, None]:
        run_id = current_trace_run_id.get()
        if run_id is None:
            mutable_summary: dict[str, object] = dict(summary or {})
            yield mutable_summary
            return

        safe_start_summary = sanitize_trace_payload(summary)
        step_record, start_event = self.repository.start_step(
            run_id=run_id,
            step_name=step_name,
            component=component,
            summary=safe_start_summary,
            payload={
                "run_id": run_id,
                "step_name": step_name,
                "component": component,
                "status": "running",
                **safe_start_summary,
            },
        )
        self.bus.publish(start_event)
        step_id = int(step_record["step_id"])
        step_seq = int(step_record["step_seq"])
        mutable_summary = dict(safe_start_summary)
        t0 = time.monotonic()
        try:
            yield mutable_summary
        except Exception as error:
            duration_ms = int((time.monotonic() - t0) * 1000)
            error_code, error_summary = redact_error_summary(error)
            safe_end = sanitize_trace_payload(mutable_summary)
            _, end_event = self.repository.complete_step(
                run_id=run_id,
                step_id=step_id,
                status="failed",
                duration_ms=duration_ms,
                summary=safe_end,
                error_code=error_code,
                error_summary=error_summary,
                payload={
                    "run_id": run_id,
                    "step_id": step_id,
                    "step_seq": step_seq,
                    "step_name": step_name,
                    "component": component,
                    "status": "failed",
                    "duration_ms": duration_ms,
                    "error_code": error_code,
                    "error_summary": error_summary,
                },
            )
            self.bus.publish(end_event)
            raise
        else:
            duration_ms = int((time.monotonic() - t0) * 1000)
            safe_end = sanitize_trace_payload(mutable_summary)
            _, end_event = self.repository.complete_step(
                run_id=run_id,
                step_id=step_id,
                status="completed",
                duration_ms=duration_ms,
                summary=safe_end,
                payload={
                    "run_id": run_id,
                    "step_id": step_id,
                    "step_seq": step_seq,
                    "step_name": step_name,
                    "component": component,
                    "status": "completed",
                    "duration_ms": duration_ms,
                    **safe_end,
                },
            )
            self.bus.publish(end_event)

    def emit_business_event(
        self,
        *,
        event_type: str,
        entity_type: str,
        entity_id: str | int | None,
        payload: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if event_type not in ALLOWED_BUSINESS_EVENTS:
            raise ValueError(f"Unsupported business event type: {event_type}")
        safe_payload = sanitize_trace_payload(payload)
        event = self.repository.record_business_event(
            event_type=event_type,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            payload=safe_payload,
            run_id=current_trace_run_id.get(),
        )
        self.bus.publish(event)
        return event

    def list_runs(self, *, limit: int = 50, status: str | None = None) -> list[dict[str, object]]:
        return self.repository.list_runs(limit=limit, status=status)

    def get_run(self, run_id: str) -> dict[str, object] | None:
        return self.repository.get_run(run_id)

    def list_events_since(self, *, since_seq: int = 0, limit: int = 200) -> list[dict[str, object]]:
        return self.repository.list_events_since(since_seq=since_seq, limit=limit)

    def subscribe(self) -> tuple[int, asyncio.Queue[dict[str, object]]]:
        return self.bus.subscribe()

    def unsubscribe(self, sub_id: int) -> None:
        self.bus.unsubscribe(sub_id)
