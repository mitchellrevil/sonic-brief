from __future__ import annotations

import time
import uuid

import structlog
from opentelemetry import trace
from fastapi import Request
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from .logging import get_logger
from .telemetry import action_context, opaque_id, capture_exception


logger = get_logger(__name__)


DEFAULT_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "connect-src 'self' https://api.openai.com https://*.azure.com; "
    "frame-ancestors 'none';"
)

DOCS_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https:; "
    "connect-src 'self' https://api.openai.com https://*.azure.com; "
    "frame-ancestors 'none';"
)

DOCS_PATHS = {"/api/docs", "/api/docs/oauth2-redirect", "/api/redoc", "/api/openapi.json"}
HEALTH_PATHS = {
    "/health",
    "/health/live",
    "/health/ready",
    "/api/health/live",
    "/api/health/ready",
    "/api/v1/health",
}


def _content_security_policy_for_path(path: str) -> str:
    if path in DOCS_PATHS:
        return DOCS_CONTENT_SECURITY_POLICY
    return DEFAULT_CONTENT_SECURITY_POLICY


def _set_response_headers(message, headers: dict[str, str]):
    if message["type"] != "http.response.start":
        return message
    names = {name.lower().encode("latin-1") for name in headers}
    response_headers = [
        (name, value)
        for name, value in message.get("headers", [])
        if name.lower() not in names
    ]
    response_headers.extend(
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in headers.items()
    )
    return {**message, "headers": response_headers}


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        headers = Headers(scope=scope)
        request_id = opaque_id(headers.get("X-Request-ID")) or str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        method = scope["method"]
        path = scope.get("path", "")
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=method,
            path=path,
        )

        started_at = time.perf_counter()
        trace.get_current_span().set_attribute("request_id", request_id)
        status_code = None

        async def send_with_request_id(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                message = _set_response_headers(message, {"X-Request-ID": request_id})
            await send(message)

        with action_context(headers.get("X-Activity-ID"), request_id=request_id):
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception as exc:
                capture_exception(exc, request_id=request_id)
                raise

        duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
        if path.rstrip("/") in HEALTH_PATHS:
            return
        logger.info(
            "http.request.completed",
            method=method,
            path=path,
            status_code=status_code,
            duration_ms=duration_ms,
        )


class InputValidationMiddleware:
    def __init__(self, app, dangerous_pattern):
        self.app = app
        self.dangerous_pattern = dangerous_pattern

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        request = Request(scope, receive=receive)
        for name, value in request.query_params.items():
            if self.dangerous_pattern.search(str(value)):
                response = JSONResponse(
                    status_code=400,
                    content={
                        "error": {
                            "code": "INVALID_INPUT",
                            "message": f"Invalid query parameter: {name}",
                            "request_id": getattr(request.state, "request_id", None),
                        }
                    },
                )
                return await response(scope, receive, send)

        if self.dangerous_pattern.search(str(request.url.path)):
            response = JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "code": "INVALID_INPUT",
                        "message": "Invalid path",
                        "request_id": getattr(request.state, "request_id", None),
                    }
                },
            )
            return await response(scope, receive, send)

        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope.get("path", "")

        async def send_with_security_headers(message):
            if message["type"] == "http.response.start":
                message = _set_response_headers(
                    message,
                    {
                        "X-Content-Type-Options": "nosniff",
                        "X-Frame-Options": "DENY",
                        "X-XSS-Protection": "1; mode=block",
                        "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
                        "Referrer-Policy": "strict-origin-when-cross-origin",
                        "Content-Security-Policy": _content_security_policy_for_path(path),
                    },
                )
            await send(message)

        await self.app(scope, receive, send_with_security_headers)
