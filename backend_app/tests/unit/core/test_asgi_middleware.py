import re
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import StreamingResponse

from app.core import middleware as middleware_module
from app.core.middleware import (
    InputValidationMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)


def _app():
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        InputValidationMiddleware,
        dangerous_pattern=re.compile(r"javascript:|\.\./", re.IGNORECASE),
    )
    app.add_middleware(RequestContextMiddleware)
    return app


def test_middleware_preserves_sse_and_adds_all_response_headers():
    app = _app()

    @app.get("/events")
    async def events():
        async def chunks():
            yield "data: first\n\n"
            yield "data: second\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    request_id = str(uuid.uuid4())
    with TestClient(app) as client:
        response = client.get("/events", headers={"X-Request-ID": request_id})

    assert response.text == "data: first\n\ndata: second\n\n"
    assert response.headers["X-Request-ID"] == request_id
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-XSS-Protection"] == "1; mode=block"
    assert response.headers["Strict-Transport-Security"] == (
        "max-age=31536000; includeSubDomains"
    )
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert response.headers["Content-Security-Policy"].startswith("default-src 'self'")


def test_middleware_rejects_dangerous_input_with_request_id():
    app = _app()

    @app.get("/safe")
    async def safe():
        return {"ok": True}

    request_id = str(uuid.uuid4())
    with TestClient(app) as client:
        response = client.get(
            "/safe", params={"redirect": "javascript:alert(1)"},
            headers={"X-Request-ID": request_id},
        )

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "INVALID_INPUT",
            "message": "Invalid query parameter: redirect",
            "request_id": request_id,
        }
    }
    assert response.headers["X-Request-ID"] == request_id


def test_request_context_captures_and_reraises_endpoint_exception(monkeypatch):
    app = _app()
    error = RuntimeError("request failed")
    captured = []
    monkeypatch.setattr(middleware_module, "capture_exception", lambda exc, **kwargs: captured.append((exc, kwargs)))

    @app.get("/error")
    async def fail():
        raise error

    with TestClient(app) as client, pytest.raises(RuntimeError, match="request failed"):
        client.get("/error")

    assert captured and captured[0][0] is error
    assert isinstance(captured[0][1]["request_id"], str)


def test_security_middleware_uses_docs_content_security_policy():
    app = _app()

    @app.get("/api/docs")
    async def docs():
        return {"ok": True}

    with TestClient(app) as client:
        response = client.get("/api/docs")

    assert "https://cdn.jsdelivr.net" in response.headers["Content-Security-Policy"]
