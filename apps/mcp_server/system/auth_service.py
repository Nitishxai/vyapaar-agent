import hashlib
import hmac
import logging
import os
import time
from collections import defaultdict, deque
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from secrets import token_urlsafe
from threading import Lock
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from nitrostack import ExecutionContext, injectable

from apps.mcp_server.system.auth_repository import AuthRepository

logger = logging.getLogger(__name__)

current_mcp_request_headers: ContextVar[dict[str, str] | None] = ContextVar(
    "current_mcp_request_headers", default=None
)

SESSION_COOKIE_NAME = "vyapaar_owner_session"
CSRF_COOKIE_NAME = "vyapaar_csrf_token"
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 900
UNKNOWN_USER_WINDOW_SECONDS = 300
UNKNOWN_USER_MAX_ATTEMPTS = 10


class AuthError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@injectable(deps=[AuthRepository])
class AuthService:
    def __init__(self, repository: AuthRepository) -> None:
        self.repository = repository
        self.hasher = PasswordHasher()
        self._dummy_hash = self.hasher.hash("dummy-timing-guard-never-used")
        self._rate_lock = Lock()
        self._unknown_attempts: dict[str, deque[float]] = defaultdict(deque)

        ttl_setting = os.environ.get("VYAPAAR_SESSION_TTL_SECONDS", "28800")
        try:
            self.session_ttl_seconds = int(ttl_setting)
        except ValueError as error:
            raise RuntimeError(
                "VYAPAAR_SESSION_TTL_SECONDS must be between 60 and 86400."
            ) from error
        if not 60 <= self.session_ttl_seconds <= 86_400:
            raise RuntimeError(
                "VYAPAAR_SESSION_TTL_SECONDS must be between 60 and 86400."
            )

        self._bootstrap_from_env()

    def _bootstrap_from_env(self) -> None:
        username = os.environ.get("VYAPAAR_OWNER_USERNAME", "owner").strip() or "owner"
        password_hash = os.environ.get("VYAPAAR_OWNER_PASSWORD_HASH", "").strip()
        raw_password = os.environ.get("VYAPAAR_OWNER_PASSWORD", "")
        if password_hash:
            self.repository.upsert_owner(username=username, password_hash=password_hash)
        elif raw_password:
            self.bootstrap_owner(username=username, password=raw_password)

    def bootstrap_owner(self, *, username: str, password: str) -> int:
        normalized = username.strip()
        if not normalized or len(password) < 8:
            raise ValueError("Owner username and password (>= 8 chars) are required.")
        password_hash = self.hasher.hash(password)
        return self.repository.upsert_owner(
            username=normalized, password_hash=password_hash
        )

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _check_unknown_rate_limit(self, key: str) -> None:
        now = time.monotonic()
        with self._rate_lock:
            bucket = self._unknown_attempts[key]
            while bucket and now - bucket[0] > UNKNOWN_USER_WINDOW_SECONDS:
                bucket.popleft()
            if len(bucket) >= UNKNOWN_USER_MAX_ATTEMPTS:
                raise AuthError(
                    "TOO_MANY_ATTEMPTS",
                    "Too many failed login attempts. Try again later.",
                    429,
                )

    def _record_unknown_attempt(self, key: str) -> None:
        now = time.monotonic()
        with self._rate_lock:
            bucket = self._unknown_attempts[key]
            bucket.append(now)

    def login(
        self,
        *,
        username: str,
        password: str,
        client_key: str = "local",
        request_id: str | None = None,
    ) -> dict[str, object]:
        req_id = request_id or f"req_{uuid4().hex}"
        normalized_user = username.strip()
        if not normalized_user or not password:
            raise AuthError("INVALID_CREDENTIALS", "Invalid username or password.", 401)

        rate_key = f"{client_key}:{normalized_user.casefold()}"
        self._check_unknown_rate_limit(rate_key)

        owner = self.repository.get_owner_by_username(normalized_user)
        now = self._now()

        if owner is None:
            try:
                self.hasher.verify(self._dummy_hash, password)
            except (VerifyMismatchError, InvalidHashError):
                pass
            self._record_unknown_attempt(rate_key)
            self.repository.record_audit(
                actor_type="owner_auth",
                actor_id="anonymous",
                action="auth.login_failed",
                entity_id=None,
                result="UNKNOWN_USER",
                request_id=req_id,
            )
            raise AuthError("INVALID_CREDENTIALS", "Invalid username or password.", 401)

        owner_id = int(owner["owner_id"])
        if int(owner["is_active"]) != 1:
            raise AuthError("ACCOUNT_DISABLED", "Owner account is disabled.", 403)

        locked_until = owner["locked_until"]
        if locked_until is not None and datetime.fromisoformat(str(locked_until)) > now:
            self.repository.record_audit(
                actor_type="owner_auth",
                actor_id=str(owner_id),
                action="auth.login_locked",
                entity_id=str(owner_id),
                result="ACCOUNT_LOCKED",
                request_id=req_id,
            )
            raise AuthError(
                "ACCOUNT_LOCKED",
                "Too many failed login attempts. Account is temporarily locked.",
                429,
            )

        try:
            self.hasher.verify(str(owner["password_hash"]), password)
        except (VerifyMismatchError, InvalidHashError):
            lock_until = (now + timedelta(seconds=LOCKOUT_SECONDS)).isoformat()
            attempts = self.repository.record_failed_attempt(
                owner_id=owner_id,
                max_attempts=MAX_FAILED_ATTEMPTS,
                lock_until=lock_until,
            )
            self.repository.record_audit(
                actor_type="owner_auth",
                actor_id=str(owner_id),
                action="auth.login_failed",
                entity_id=str(owner_id),
                result=f"INVALID_PASSWORD:attempts={attempts}",
                request_id=req_id,
            )
            if attempts >= MAX_FAILED_ATTEMPTS:
                raise AuthError(
                    "ACCOUNT_LOCKED",
                    "Too many failed login attempts. Account is temporarily locked.",
                    429,
                )
            raise AuthError("INVALID_CREDENTIALS", "Invalid username or password.", 401)

        if self.hasher.check_needs_rehash(str(owner["password_hash"])):
            self.repository.upsert_owner(
                username=str(owner["username"]),
                password_hash=self.hasher.hash(password),
            )

        self.repository.reset_failed_attempts(owner_id)
        session_token = token_urlsafe(32)
        csrf_token = token_urlsafe(32)
        expires_at = (now + timedelta(seconds=self.session_ttl_seconds)).isoformat()
        self.repository.create_session(
            owner_id=owner_id,
            session_token_hash=self._token_hash(session_token),
            csrf_token_hash=self._token_hash(csrf_token),
            created_at=now.isoformat(),
            expires_at=expires_at,
        )
        self.repository.record_audit(
            actor_type="owner",
            actor_id=str(owner["username"]),
            action="auth.login_success",
            entity_id=str(owner_id),
            result="SESSION_CREATED",
            request_id=req_id,
        )
        return {
            "authenticated": True,
            "owner_id": owner_id,
            "username": str(owner["username"]),
            "role": str(owner["role"]),
            "expires_at": expires_at,
            "session_token": session_token,
            "csrf_token": csrf_token,
        }

    def verify_session(self, session_token: str | None) -> dict[str, object]:
        if not session_token or not session_token.strip():
            raise AuthError("UNAUTHENTICATED", "Owner authentication is required.", 401)
        row = self.repository.get_session_by_token_hash(
            self._token_hash(session_token.strip())
        )
        if row is None:
            raise AuthError("UNAUTHENTICATED", "Invalid owner session.", 401)
        if row["revoked_at"] is not None:
            raise AuthError("SESSION_REVOKED", "Owner session has been revoked.", 401)
        if datetime.fromisoformat(str(row["expires_at"])) <= self._now():
            raise AuthError("SESSION_EXPIRED", "Owner session has expired.", 401)
        if int(row["is_active"]) != 1:
            raise AuthError("ACCOUNT_DISABLED", "Owner account is disabled.", 403)
        if str(row["role"]) != "owner":
            raise AuthError("FORBIDDEN", "Owner role is required.", 403)
        return row

    def verify_csrf(self, session: dict[str, object], csrf_token: str | None) -> None:
        if not csrf_token or not csrf_token.strip():
            raise AuthError("CSRF_TOKEN_INVALID", "Missing CSRF token.", 403)
        provided_hash = self._token_hash(csrf_token.strip())
        if not hmac.compare_digest(str(session["csrf_token_hash"]), provided_hash):
            raise AuthError("CSRF_TOKEN_INVALID", "Invalid CSRF token.", 403)

    def logout(
        self,
        *,
        session_token: str | None,
        csrf_token: str | None,
        request_id: str | None = None,
    ) -> None:
        req_id = request_id or f"req_{uuid4().hex}"
        session = self.verify_session(session_token)
        self.verify_csrf(session, csrf_token)
        self.repository.revoke_session_by_token_hash(
            str(session["session_token_hash"])
        )
        self.repository.record_audit(
            actor_type="owner",
            actor_id=str(session["username"]),
            action="auth.logout",
            entity_id=str(session["owner_id"]),
            result="REVOKED",
            request_id=req_id,
        )

    def revoke_all(
        self,
        *,
        session_token: str | None,
        csrf_token: str | None,
        request_id: str | None = None,
    ) -> int:
        req_id = request_id or f"req_{uuid4().hex}"
        session = self.verify_session(session_token)
        self.verify_csrf(session, csrf_token)
        count = self.repository.revoke_all_sessions_for_owner(int(session["owner_id"]))
        self.repository.record_audit(
            actor_type="owner",
            actor_id=str(session["username"]),
            action="auth.revoke_all",
            entity_id=str(session["owner_id"]),
            result=f"REVOKED_COUNT={count}",
            request_id=req_id,
        )
        return count

    @staticmethod
    def _headers_lower(headers: dict[str, str]) -> dict[str, str]:
        return {k.lower(): v for k, v in headers.items()}

    def authorize_mcp_owner(self, context: ExecutionContext) -> dict[str, object]:
        headers = {
            **self._headers_lower(current_mcp_request_headers.get() or {}),
            **self._headers_lower(context.mcp_headers or {}),
        }
        auth_header = headers.get("authorization", "")
        if auth_header:
            scheme, _, token = auth_header.partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return self.verify_session(token.strip())

        cookie_header = headers.get("cookie", "")
        if cookie_header:
            parsed = SimpleCookie()
            parsed.load(cookie_header)
            morsel = parsed.get(SESSION_COOKIE_NAME)
            if morsel is not None and morsel.value:
                session = self.verify_session(morsel.value)
                self.verify_csrf(session, headers.get("x-csrf-token"))
                return session

        self.repository.record_audit(
            actor_type="mcp",
            actor_id="unauthenticated",
            action="auth.unauthorized_mcp_mutation",
            entity_id=context.tool_name,
            result="UNAUTHENTICATED",
            request_id=context.request_id,
        )
        raise AuthError(
            "UNAUTHORIZED",
            "Owner authentication is required for inventory mutations.",
            401,
        )
