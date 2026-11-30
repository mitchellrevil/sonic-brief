"""Authentication distinguishes user rejection from unavailable persistence."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from azure.core.exceptions import ServiceRequestError, ServiceResponseError
from azure.cosmos.exceptions import CosmosHttpResponseError
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.core.auth import clear_resolved_auth_user_cache, get_current_user, get_current_user_sse

pytestmark = pytest.mark.unit
TOKEN = "eyJhbGciOiJIUzI1NiJ9.e30."
PRIVATE_MESSAGE = "private database diagnostics and access credentials"


@pytest.fixture(autouse=True)
async def clear_auth_cache():
    await clear_resolved_auth_user_cache()
    yield
    await clear_resolved_auth_user_cache()


def request():
    return SimpleNamespace(
        state=SimpleNamespace(current_user=None),
        headers={"authorization": f"Bearer {TOKEN}"},
        cookies={"access_token": TOKEN},
    )


async def authenticate(source, repository):
    config = SimpleNamespace(jwt_algorithm="HS256")
    if source == "sse":
        return await get_current_user_sse(request(), repository, config)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=TOKEN)
    return await get_current_user(request(), credentials if source == "bearer" else None, repository, config)


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["bearer", "cookie", "sse"])
@pytest.mark.parametrize("error", [
    CosmosHttpResponseError(status_code=503, message=PRIVATE_MESSAGE),
    CosmosHttpResponseError(status_code=429, message=PRIVATE_MESSAGE),
    CosmosHttpResponseError(status_code=401, message=PRIVATE_MESSAGE),
    CosmosHttpResponseError(status_code=403, message=PRIVATE_MESSAGE),
    ServiceRequestError(PRIVATE_MESSAGE),
    ServiceResponseError(PRIVATE_MESSAGE),
])
async def test_storage_outage_is_safe_503_and_same_token_recovers(source, error):
    repository = AsyncMock()
    repository.get_by_id.side_effect = [error, {"id": "user", "is_active": True}]
    with (
        patch("app.services.auth.identity_service.decode_token", return_value={"sub": "user"}),
        patch("app.core.auth.logger", new=Mock()) as logger,
    ):
        with pytest.raises(HTTPException) as failure:
            await authenticate(source, repository)
        assert failure.value.status_code == 503
        assert failure.value.detail == "Authentication service unavailable"
        assert not failure.value.headers
        expected_event = "auth.sse_user_lookup_cosmos_failed" if source == "sse" else "auth.user_lookup_cosmos_failed"
        logger.error.assert_called_once_with(
            expected_event, status_code=getattr(error, "status_code", None), error_type=type(error).__name__,
        )
        # An unavailable lookup must not cache a failed identity or require a new token.
        assert (await authenticate(source, repository))["id"] == "user"
    assert repository.get_by_id.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["bearer", "cookie", "sse"])
@pytest.mark.parametrize("user", [None, {"id": "user", "is_active": False}])
async def test_missing_or_inactive_identity_remains_401(source, user):
    repository = AsyncMock()
    repository.get_by_id.return_value = user
    with patch("app.services.auth.identity_service.decode_token", return_value={"sub": "user"}):
        with pytest.raises(HTTPException) as failure:
            await authenticate(source, repository)
    assert failure.value.status_code == 401
