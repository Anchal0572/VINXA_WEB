from __future__ import annotations

import hmac
import re
import uuid
from collections.abc import Awaitable, Callable

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import get_settings
from app.core.logging import meeting_id_ctx, request_id_ctx
from app.core.metrics import HTTP_REQUESTS_TOTAL
from app.core.rate_limit import check_rate_limit
from app.core.security import COOKIE_NAME, CSRF_COOKIE_NAME, CSRF_HEADER_NAME, decode_access_token

_MEETING_ID_PATH_RE = re.compile(r"/api/meetings/([0-9a-fA-F-]{36})")
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
_CSRF_EXEMPT_PATHS = {
    "/api/auth/login",
    "/api/auth/signup",
    "/api/auth/logout",
    "/api/webhooks/recall",
    "/api/webhooks/telegram",
}


def _normalize_metrics_path(path: str) -> str:
    return re.sub(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        "{id}",
        path,
    )


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Attach correlation X-Request-ID and meeting_id log context, plus Prometheus count."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Bind request_id and meeting_id contextvars and record HTTP metrics."""
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        req_token = request_id_ctx.set(request_id)

        match = _MEETING_ID_PATH_RE.search(request.url.path)
        meeting_id = match.group(1) if match else "-"
        mtg_token = meeting_id_ctx.set(meeting_id)

        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            if request.url.path != "/metrics":
                HTTP_REQUESTS_TOTAL.labels(
                    method=request.method,
                    path=_normalize_metrics_path(request.url.path),
                    status=str(response.status_code),
                ).inc()
            return response
        finally:
            meeting_id_ctx.reset(mtg_token)
            request_id_ctx.reset(req_token)


class CSRFMiddleware(BaseHTTPMiddleware):
    """Enforce double-submit CSRF protection for cookie-authenticated mutating requests."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Verify X-CSRF-Token matches vinxa_csrf cookie when vinxa_token cookie is present."""
        settings = get_settings()
        if not settings.CSRF_ENABLED or request.method in _SAFE_METHODS:
            return await call_next(request)

        if request.url.path in _CSRF_EXEMPT_PATHS or request.url.path.startswith("/api/webhooks/"):
            return await call_next(request)

        # Only enforce CSRF when cookie authentication is used on the request.
        auth_cookie = request.cookies.get(COOKIE_NAME)
        if not auth_cookie:
            return await call_next(request)

        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
        csrf_header = request.headers.get(CSRF_HEADER_NAME)
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "csrf_failed",
                        "message": "Missing or invalid CSRF token.",
                        "request_id": request_id_ctx.get("-"),
                    }
                },
            )
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Apply per-IP and per-user fixed-window rate limits."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Check IP and authenticated user rate limits before handling the request."""
        settings = get_settings()
        if not settings.RATE_LIMIT_ENABLED or request.url.path in {"/health", "/metrics"}:
            return await call_next(request)

        client_ip = (
            request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or (request.client.host if request.client else "unknown")
        )
        is_auth_route = request.url.path.startswith("/api/auth/")
        ip_limit = (
            settings.AUTH_RATE_LIMIT_PER_MINUTE
            if is_auth_route
            else settings.RATE_LIMIT_PER_MINUTE
        )
        scope = "auth_ip" if is_auth_route else "ip"
        allowed, retry_after = await check_rate_limit(f"{scope}:{client_ip}", ip_limit)
        if not allowed:
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(retry_after)},
                content={
                    "error": {
                        "code": "rate_limited",
                        "message": "Too many requests from this IP. Please retry shortly.",
                        "request_id": request_id_ctx.get("-"),
                    }
                },
            )

        token = request.cookies.get(COOKIE_NAME)
        if token:
            user_id = decode_access_token(token)
            if user_id is not None:
                user_allowed, user_retry = await check_rate_limit(
                    f"user:{user_id}",
                    settings.RATE_LIMIT_PER_MINUTE,
                )
                if not user_allowed:
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": str(user_retry)},
                        content={
                            "error": {
                                "code": "rate_limited",
                                "message": "User rate limit exceeded. Please retry shortly.",
                                "request_id": request_id_ctx.get("-"),
                            }
                        },
                    )

        return await call_next(request)
