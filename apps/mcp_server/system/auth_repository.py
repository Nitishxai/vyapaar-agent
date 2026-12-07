import json
import os
import sqlite3
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator

from nitrostack import injectable

from apps.mcp_server.inventory.inventory_repository import ProductRepository


@injectable(deps=[ProductRepository])
class AuthRepository:
    def __init__(self, products: ProductRepository) -> None:
        self.database_path = products.database_path
        self._initialized_paths: set[Path] = set()
        self._ensure_schema(self.database_path)

    def _active_db_path(self) -> Path:
        return self.database_path

    def _ensure_schema(self, db_path: Path) -> None:
        if db_path in self._initialized_paths:
            return
        db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(db_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            with connection:
                connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS owner_users (
                    owner_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'owner' CHECK (role = 'owner'),
                    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                    failed_attempts INTEGER NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
                    locked_until TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS owner_sessions (
                    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_token_hash TEXT NOT NULL UNIQUE,
                    csrf_token_hash TEXT NOT NULL,
                    owner_id INTEGER NOT NULL
                        REFERENCES owner_users(owner_id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                );
                CREATE INDEX IF NOT EXISTS owner_sessions_owner_idx
                    ON owner_sessions(owner_id, expires_at);
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT,
                    before_json TEXT,
                    after_json TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._initialized_paths.add(db_path)
        finally:
            connection.close()

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        db_path = self._active_db_path()
        self._ensure_schema(db_path)
        connection = sqlite3.connect(db_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @contextmanager
    def _write_connection(self) -> Generator[sqlite3.Connection, None, None]:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def upsert_owner(self, *, username: str, password_hash: str) -> int:
        now = self._now()
        with self._write_connection() as connection:
            existing = connection.execute(
                "SELECT owner_id FROM owner_users WHERE username = ?",
                (username,),
            ).fetchone()
            if existing is not None:
                connection.execute(
                    """
                    UPDATE owner_users
                    SET password_hash = ?, is_active = 1, updated_at = ?
                    WHERE owner_id = ?
                    """,
                    (password_hash, now, int(existing["owner_id"])),
                )
                return int(existing["owner_id"])
            cursor = connection.execute(
                """
                INSERT INTO owner_users
                    (username, password_hash, role, is_active, failed_attempts,
                     locked_until, created_at, updated_at)
                VALUES (?, ?, 'owner', 1, 0, NULL, ?, ?)
                """,
                (username, password_hash, now, now),
            )
            return int(cursor.lastrowid)

    def get_owner_by_username(self, username: str) -> dict[str, object] | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT owner_id, username, password_hash, role, is_active,
                       failed_attempts, locked_until
                FROM owner_users
                WHERE username = ?
                """,
                (username,),
            ).fetchone()
            return dict(row) if row is not None else None

    def record_failed_attempt(
        self, *, owner_id: int, max_attempts: int, lock_until: str
    ) -> int:
        now = self._now()
        with self._write_connection() as connection:
            row = connection.execute(
                "SELECT failed_attempts FROM owner_users WHERE owner_id = ?",
                (owner_id,),
            ).fetchone()
            if row is None:
                return 0
            attempts = int(row["failed_attempts"]) + 1
            locked_value = lock_until if attempts >= max_attempts else None
            connection.execute(
                """
                UPDATE owner_users
                SET failed_attempts = ?, locked_until = COALESCE(?, locked_until),
                    updated_at = ?
                WHERE owner_id = ?
                """,
                (attempts, locked_value, now, owner_id),
            )
            return attempts

    def reset_failed_attempts(self, owner_id: int) -> None:
        now = self._now()
        with self._write_connection() as connection:
            connection.execute(
                """
                UPDATE owner_users
                SET failed_attempts = 0, locked_until = NULL, updated_at = ?
                WHERE owner_id = ?
                """,
                (now, owner_id),
            )

    def create_session(
        self,
        *,
        owner_id: int,
        session_token_hash: str,
        csrf_token_hash: str,
        created_at: str,
        expires_at: str,
    ) -> int:
        with self._write_connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO owner_sessions
                    (session_token_hash, csrf_token_hash, owner_id,
                     created_at, expires_at, revoked_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (
                    session_token_hash,
                    csrf_token_hash,
                    owner_id,
                    created_at,
                    expires_at,
                ),
            )
            return int(cursor.lastrowid)

    def get_session_by_token_hash(
        self, session_token_hash: str
    ) -> dict[str, object] | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT s.session_id, s.session_token_hash, s.csrf_token_hash,
                       s.owner_id, s.created_at, s.expires_at, s.revoked_at,
                       u.username, u.role, u.is_active
                FROM owner_sessions s
                JOIN owner_users u ON u.owner_id = s.owner_id
                WHERE s.session_token_hash = ?
                """,
                (session_token_hash,),
            ).fetchone()
            return dict(row) if row is not None else None

    def revoke_session_by_token_hash(self, session_token_hash: str) -> bool:
        now = self._now()
        with self._write_connection() as connection:
            cursor = connection.execute(
                """
                UPDATE owner_sessions
                SET revoked_at = ?
                WHERE session_token_hash = ? AND revoked_at IS NULL
                """,
                (now, session_token_hash),
            )
            return cursor.rowcount > 0

    def revoke_all_sessions_for_owner(self, owner_id: int) -> int:
        now = self._now()
        with self._write_connection() as connection:
            cursor = connection.execute(
                """
                UPDATE owner_sessions
                SET revoked_at = ?
                WHERE owner_id = ? AND revoked_at IS NULL
                """,
                (now, owner_id),
            )
            return int(cursor.rowcount)

    def record_audit(
        self,
        *,
        actor_type: str,
        actor_id: str,
        action: str,
        entity_id: str | None,
        result: str,
        request_id: str,
    ) -> None:
        with self._write_connection() as connection:
            connection.execute(
                """
                INSERT INTO audit_logs
                    (actor_type, actor_id, action, entity_type, entity_id,
                     before_json, after_json, request_id, created_at)
                VALUES (?, ?, ?, 'owner_auth', ?, NULL, ?, ?, ?)
                """,
                (
                    actor_type,
                    actor_id,
                    action,
                    entity_id,
                    json.dumps({"result": result}, separators=(",", ":"), sort_keys=True),
                    request_id,
                    self._now(),
                ),
            )
