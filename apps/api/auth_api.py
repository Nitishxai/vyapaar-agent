import os
from collections.abc import Callable

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from apps.mcp_server.system.auth_service import (
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    AuthError,
    AuthService,
)


class OwnerLoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


def _extract_session_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "")
    if auth_header:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return token.strip()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    return cookie_token.strip() if cookie_token and cookie_token.strip() else None


def require_owner_session(
    request: Request,
    auth_service: AuthService,
    *,
    require_csrf: bool = False,
) -> dict[str, object]:
    auth_header = request.headers.get("authorization", "")
    if auth_header:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return auth_service.verify_session(token.strip())

    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    session = auth_service.verify_session(cookie_token)
    if require_csrf:
        auth_service.verify_csrf(session, request.headers.get("x-csrf-token"))
    return session


def _is_secure_cookie(request: Request) -> bool:
    return (
        request.url.scheme == "https"
        or os.environ.get("VYAPAAR_COOKIE_SECURE", "").strip().lower() == "true"
    )


def create_auth_router(
    get_auth_service: Callable[[], AuthService],
) -> APIRouter:
    router = APIRouter(prefix="/auth")

    @router.post("/login")
    async def login_owner(body: OwnerLoginInput, request: Request) -> JSONResponse:
        service = get_auth_service()
        client_host = request.client.host if request.client else "local"
        result = service.login(
            username=body.username,
            password=body.password,
            client_key=client_host,
            request_id=request.state.request_id,
        )
        secure = _is_secure_cookie(request)
        response = JSONResponse(
            status_code=200,
            content={
                "authenticated": True,
                "username": result["username"],
                "role": result["role"],
                "expires_at": result["expires_at"],
                "csrf_token": result["csrf_token"],
            },
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=str(result["session_token"]),
            httponly=True,
            secure=secure,
            samesite="lax",
            path="/",
            max_age=service.session_ttl_seconds,
        )
        response.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=str(result["csrf_token"]),
            httponly=False,
            secure=secure,
            samesite="lax",
            path="/",
            max_age=service.session_ttl_seconds,
        )
        return response

    @router.get("/session")
    async def get_owner_session(request: Request) -> dict[str, object]:
        session = require_owner_session(request, get_auth_service(), require_csrf=False)
        return {
            "authenticated": True,
            "username": session["username"],
            "role": session["role"],
            "expires_at": session["expires_at"],
        }

    @router.post("/logout")
    async def logout_owner(
        request: Request,
        x_csrf_token: str | None = Header(default=None),
    ) -> JSONResponse:
        service = get_auth_service()
        token = _extract_session_token(request)
        service.logout(
            session_token=token,
            csrf_token=x_csrf_token,
            request_id=request.state.request_id,
        )
        response = JSONResponse(status_code=200, content={"logged_out": True})
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        response.delete_cookie(CSRF_COOKIE_NAME, path="/")
        return response

    @router.post("/revoke-all")
    async def revoke_all_owner_sessions(
        request: Request,
        x_csrf_token: str | None = Header(default=None),
    ) -> JSONResponse:
        service = get_auth_service()
        token = _extract_session_token(request)
        revoked = service.revoke_all(
            session_token=token,
            csrf_token=x_csrf_token,
            request_id=request.state.request_id,
        )
        response = JSONResponse(
            status_code=200, content={"revoked_sessions": revoked}
        )
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        response.delete_cookie(CSRF_COOKIE_NAME, path="/")
        return response

    return router
