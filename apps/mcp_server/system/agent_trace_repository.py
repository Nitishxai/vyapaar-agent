import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.system.migrations import run_migrations


@injectable(deps=[ProductRepository])
class AgentTraceRepository:
    def __init__(
        self,
        products: ProductRepository | None = None,
        *,
        database_path: str | Path | None = None,
    ) -> None:
        if database_path is not None:
            self.database_path = Path(database_path).expanduser().resolve()
            run_migrations(self.database_path)
        elif products is not None:
            self.database_path = products.database_path
        else:
            default_products = ProductRepository()
            self.database_path = default_products.database_path

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        connection = sqlite3.connect(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _serialize_run(row: sqlite3.Row) -> dict[str, object]:
        return {
            "run_id": str(row["run_id"]),
            "correlation_id": str(row["correlation_id"]),
            "trigger_source": str(row["trigger_source"]),
            "operation_name": str(row["operation_name"]),
            "actor_type": str(row["actor_type"]),
            "actor_id": str(row["actor_id"]),
            "status": str(row["status"]),
            "error_code": row["error_code"],
            "error_summary": row["error_summary"],
            "started_at": str(row["started_at"]),
            "completed_at": row["completed_at"],
            "duration_ms": int(row["duration_ms"]) if row["duration_ms"] is not None else None,
        }

    @staticmethod
    def _serialize_step(row: sqlite3.Row) -> dict[str, object]:
        try:
            summary = json.loads(str(row["summary_json"]))
        except ValueError:
            summary = {}
        return {
            "step_id": int(row["step_id"]),
            "run_id": str(row["run_id"]),
            "step_seq": int(row["step_seq"]),
            "step_name": str(row["step_name"]),
            "component": str(row["component"]),
            "status": str(row["status"]),
            "summary": summary if isinstance(summary, dict) else {},
            "error_code": row["error_code"],
            "error_summary": row["error_summary"],
            "started_at": str(row["started_at"]),
            "completed_at": row["completed_at"],
            "duration_ms": int(row["duration_ms"]) if row["duration_ms"] is not None else None,
        }

    @staticmethod
    def _serialize_event(row: sqlite3.Row) -> dict[str, object]:
        try:
            payload = json.loads(str(row["payload_json"]))
        except ValueError:
            payload = {}
        return {
            "event_seq": int(row["event_seq"]),
            "event_type": str(row["event_type"]),
            "run_id": row["run_id"],
            "step_id": int(row["step_id"]) if row["step_id"] is not None else None,
            "entity_type": row["entity_type"],
            "entity_id": row["entity_id"],
            "payload": payload if isinstance(payload, dict) else {},
            "created_at": str(row["created_at"]),
        }

    def create_run(
        self,
        *,
        run_id: str,
        correlation_id: str,
        trigger_source: str,
        operation_name: str,
        actor_type: str,
        actor_id: str,
        payload: dict[str, object],
    ) -> tuple[dict[str, object], dict[str, object]]:
        now_iso = self._now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO agent_runs (
                    run_id, correlation_id, trigger_source, operation_name,
                    actor_type, actor_id, status, started_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'running', ?)
                """,
                (
                    run_id,
                    correlation_id,
                    trigger_source,
                    operation_name,
                    actor_type,
                    actor_id,
                    now_iso,
                ),
            )
            cursor = connection.execute(
                """
                INSERT INTO stream_events (
                    event_type, run_id, step_id, entity_type, entity_id, payload_json, created_at
                )
                VALUES ('agent.run.started', ?, NULL, 'agent_run', ?, ?, ?)
                """,
                (run_id, run_id, json.dumps(payload, separators=(",", ":")), now_iso),
            )
            event_seq = int(cursor.lastrowid)
            run_row = connection.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            event_row = connection.execute(
                "SELECT * FROM stream_events WHERE event_seq = ?", (event_seq,)
            ).fetchone()
        return self._serialize_run(run_row), self._serialize_event(event_row)

    def complete_run(
        self,
        *,
        run_id: str,
        status: str,
        duration_ms: int,
        error_code: str | None = None,
        error_summary: str | None = None,
        payload: dict[str, object],
    ) -> tuple[dict[str, object], dict[str, object]]:
        now_iso = self._now_iso()
        event_type = "agent.run.completed" if status == "completed" else "agent.run.failed"
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE agent_runs
                SET status = ?, error_code = ?, error_summary = ?,
                    completed_at = ?, duration_ms = ?
                WHERE run_id = ?
                """,
                (status, error_code, error_summary, now_iso, max(0, duration_ms), run_id),
            )
            cursor = connection.execute(
                """
                INSERT INTO stream_events (
                    event_type, run_id, step_id, entity_type, entity_id, payload_json, created_at
                )
                VALUES (?, ?, NULL, 'agent_run', ?, ?, ?)
                """,
                (event_type, run_id, run_id, json.dumps(payload, separators=(",", ":")), now_iso),
            )
            event_seq = int(cursor.lastrowid)
            run_row = connection.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            event_row = connection.execute(
                "SELECT * FROM stream_events WHERE event_seq = ?", (event_seq,)
            ).fetchone()
        return self._serialize_run(run_row), self._serialize_event(event_row)

    def start_step(
        self,
        *,
        run_id: str,
        step_name: str,
        component: str,
        summary: dict[str, object],
        payload: dict[str, object],
    ) -> tuple[dict[str, object], dict[str, object]]:
        now_iso = self._now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            seq_row = connection.execute(
                "SELECT COALESCE(MAX(step_seq), 0) + 1 AS next_seq FROM agent_steps WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            step_seq = int(seq_row["next_seq"])
            step_cursor = connection.execute(
                """
                INSERT INTO agent_steps (
                    run_id, step_seq, step_name, component, status, summary_json, started_at
                )
                VALUES (?, ?, ?, ?, 'running', ?, ?)
                """,
                (
                    run_id,
                    step_seq,
                    step_name,
                    component,
                    json.dumps(summary, separators=(",", ":")),
                    now_iso,
                ),
            )
            step_id = int(step_cursor.lastrowid)
            event_payload = {**payload, "step_id": step_id, "step_seq": step_seq}
            event_cursor = connection.execute(
                """
                INSERT INTO stream_events (
                    event_type, run_id, step_id, entity_type, entity_id, payload_json, created_at
                )
                VALUES ('agent.step.started', ?, ?, 'agent_step', ?, ?, ?)
                """,
                (
                    run_id,
                    step_id,
                    str(step_id),
                    json.dumps(event_payload, separators=(",", ":")),
                    now_iso,
                ),
            )
            event_seq = int(event_cursor.lastrowid)
            step_row = connection.execute(
                "SELECT * FROM agent_steps WHERE step_id = ?", (step_id,)
            ).fetchone()
            event_row = connection.execute(
                "SELECT * FROM stream_events WHERE event_seq = ?", (event_seq,)
            ).fetchone()
        return self._serialize_step(step_row), self._serialize_event(event_row)

    def complete_step(
        self,
        *,
        run_id: str,
        step_id: int,
        status: str,
        duration_ms: int,
        summary: dict[str, object],
        error_code: str | None = None,
        error_summary: str | None = None,
        payload: dict[str, object],
    ) -> tuple[dict[str, object], dict[str, object]]:
        now_iso = self._now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE agent_steps
                SET status = ?, summary_json = ?, error_code = ?, error_summary = ?,
                    completed_at = ?, duration_ms = ?
                WHERE step_id = ? AND run_id = ?
                """,
                (
                    status,
                    json.dumps(summary, separators=(",", ":")),
                    error_code,
                    error_summary,
                    now_iso,
                    max(0, duration_ms),
                    step_id,
                    run_id,
                ),
            )
            event_cursor = connection.execute(
                """
                INSERT INTO stream_events (
                    event_type, run_id, step_id, entity_type, entity_id, payload_json, created_at
                )
                VALUES ('agent.step.completed', ?, ?, 'agent_step', ?, ?, ?)
                """,
                (
                    run_id,
                    step_id,
                    str(step_id),
                    json.dumps(payload, separators=(",", ":")),
                    now_iso,
                ),
            )
            event_seq = int(event_cursor.lastrowid)
            step_row = connection.execute(
                "SELECT * FROM agent_steps WHERE step_id = ?", (step_id,)
            ).fetchone()
            event_row = connection.execute(
                "SELECT * FROM stream_events WHERE event_seq = ?", (event_seq,)
            ).fetchone()
        return self._serialize_step(step_row), self._serialize_event(event_row)

    def record_business_event(
        self,
        *,
        event_type: str,
        entity_type: str,
        entity_id: str | None,
        payload: dict[str, object],
        run_id: str | None = None,
    ) -> dict[str, object]:
        now_iso = self._now_iso()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            resolved_run_id = run_id
            if resolved_run_id is not None:
                exists = connection.execute(
                    "SELECT 1 FROM agent_runs WHERE run_id = ?", (resolved_run_id,)
                ).fetchone()
                if exists is None:
                    resolved_run_id = None
            cursor = connection.execute(
                """
                INSERT INTO stream_events (
                    event_type, run_id, step_id, entity_type, entity_id, payload_json, created_at
                )
                VALUES (?, ?, NULL, ?, ?, ?, ?)
                """,
                (
                    event_type,
                    resolved_run_id,
                    entity_type,
                    entity_id,
                    json.dumps(payload, separators=(",", ":")),
                    now_iso,
                ),
            )
            event_seq = int(cursor.lastrowid)
            event_row = connection.execute(
                "SELECT * FROM stream_events WHERE event_seq = ?", (event_seq,)
            ).fetchone()
        return self._serialize_event(event_row)

    def list_runs(self, *, limit: int = 50, status: str | None = None) -> list[dict[str, object]]:
        safe_limit = max(1, min(limit, 200))
        with self._connection() as connection:
            if status in {"running", "completed", "failed"}:
                rows = connection.execute(
                    """
                    SELECT r.*, COUNT(s.step_id) AS step_count
                    FROM agent_runs r
                    LEFT JOIN agent_steps s ON s.run_id = r.run_id
                    WHERE r.status = ?
                    GROUP BY r.run_id
                    ORDER BY r.started_at DESC
                    LIMIT ?
                    """,
                    (status, safe_limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT r.*, COUNT(s.step_id) AS step_count
                    FROM agent_runs r
                    LEFT JOIN agent_steps s ON s.run_id = r.run_id
                    GROUP BY r.run_id
                    ORDER BY r.started_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        results: list[dict[str, object]] = []
        for row in rows:
            item = self._serialize_run(row)
            item["step_count"] = int(row["step_count"])
            results.append(item)
        return results

    def get_run(self, run_id: str) -> dict[str, object] | None:
        with self._connection() as connection:
            run_row = connection.execute(
                "SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                return None
            step_rows = connection.execute(
                "SELECT * FROM agent_steps WHERE run_id = ? ORDER BY step_seq ASC",
                (run_id,),
            ).fetchall()
        result = self._serialize_run(run_row)
        result["steps"] = [self._serialize_step(row) for row in step_rows]
        return result

    def list_events_since(
        self, *, since_seq: int = 0, limit: int = 200
    ) -> list[dict[str, object]]:
        safe_limit = max(1, min(limit, 500))
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM stream_events
                WHERE event_seq > ?
                ORDER BY event_seq ASC
                LIMIT ?
                """,
                (max(0, since_seq), safe_limit),
            ).fetchall()
        return [self._serialize_event(row) for row in rows]
