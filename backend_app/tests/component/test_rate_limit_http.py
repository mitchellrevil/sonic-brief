"""Exercise the real limiter through nested FastAPI routers, without Azure/Redis."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import NoScriptError

from app.core import rate_limit


def limited_app(*limits):
    @asynccontextmanager
    async def lifespan(app):
        await rate_limit.init_rate_limiter(None)
        yield
        await rate_limit.close_rate_limiter()

    app = FastAPI(lifespan=lifespan)
    router = APIRouter(prefix="/items", dependencies=[Depends(limit) for limit in limits])
    router.add_api_route("/{item_id}", lambda item_id: {"id": item_id}, methods=["GET", "POST"])
    api = APIRouter(prefix="/api/v1")
    api.include_router(router)
    app.include_router(api)
    return app


@pytest.mark.parametrize("limit", [
    rate_limit.login_limit, rate_limit.auth_mutation_limit, rate_limit.upload_limit,
    rate_limit.expensive_operation_limit, rate_limit.admin_mutation_limit,
    rate_limit.standard_rate_limit,
])
def test_limited_nested_routes_accept_requests(limit):
    with TestClient(limited_app(limit)) as client:
        response = client.get("/api/v1/items/one")
    assert response.status_code == 200
    assert response.json() == {"id": "one"}


def test_limits_are_enforced_and_isolated_by_path_method_and_client():
    with TestClient(limited_app(rate_limit.login_limit)) as client:
        for _ in range(5):
            assert client.get("/api/v1/items/one").status_code == 200
        blocked = client.get("/api/v1/items/one")
        assert blocked.status_code == 429
        assert 0 < int(blocked.headers["Retry-After"]) <= 60
        assert client.get("/api/v1/items/two").status_code == 200
        assert client.post("/api/v1/items/one").status_code == 200
        assert client.get("/api/v1/items/one", headers={"X-Forwarded-For": "192.0.2.10"}).status_code == 200


def test_different_limits_on_one_route_keep_separate_counters():
    with TestClient(limited_app(rate_limit.auth_mutation_limit, rate_limit.login_limit)) as client:
        for _ in range(5):
            assert client.get("/api/v1/items/one").status_code == 200
        assert client.get("/api/v1/items/one").status_code == 429


def test_window_expires_without_waiting(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(monotonic=lambda: clock.now))
    with TestClient(limited_app(rate_limit.login_limit)) as client:
        for _ in range(5):
            assert client.get("/api/v1/items/one").status_code == 200
        assert client.get("/api/v1/items/one").status_code == 429
        clock.now += 61
        assert client.get("/api/v1/items/one").status_code == 200


def test_redis_script_is_reloaded_after_eviction():
    with TestClient(limited_app(rate_limit.login_limit)) as client:
        store = rate_limit.FastAPILimiter.redis
        store.evalsha = AsyncMock(side_effect=[NoScriptError(), 0])
        store.script_load = AsyncMock(return_value="reloaded-script")
        assert client.get("/api/v1/items/one").status_code == 200
        assert store.evalsha.await_count == 2
        store.script_load.assert_awaited_once_with(rate_limit.FastAPILimiter.lua_script)
