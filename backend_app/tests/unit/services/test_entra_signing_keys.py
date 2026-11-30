"""Exercise request-level auth with real RSA signatures and PyJWT key caching."""
import asyncio
import io
import json
import time
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.error import URLError

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.errors.domain import ApplicationError, AuthenticationError
from app.services.auth.identity_service import AuthIdentityService, _get_entra_validator

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def clear_validators():
    _get_entra_validator.cache_clear()
    yield
    _get_entra_validator.cache_clear()


@pytest.fixture(scope="module")
def signing_keys():
    return [rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2)]


def key_set(key, kid="key-1"):
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return {"keys": [{**jwk, "kid": kid, "use": "sig"}]}


def token(key, kid="key-1", **overrides):
    now = int(time.time())
    claims = {
        "iss": "https://login.microsoftonline.com/tenant/v2.0",
        "tid": "tenant", "oid": "object", "aud": "api://client",
        "scp": "access_as_user", "azp": "client", "iat": now,
        "exp": now + 300,
    }
    return jwt.encode({**claims, **overrides}, key, algorithm="RS256", headers={"kid": kid})


def service(**config_changes):
    config = {
        "jwt_algorithm": "HS256", "microsoft_tenant_id": "tenant",
        "microsoft_client_id": "client", "entra_api_scope": "api://client/access_as_user",
        "microsoft_jwks_timeout_seconds": 2.5,
    }
    repository = AsyncMock()
    repository.get_by_entra_identity.return_value = {"id": "user", "is_active": True}
    return AuthIdentityService(
        user_repository=repository, config=SimpleNamespace(**{**config, **config_changes})
    )


def stub_transport(monkeypatch, fetch):
    # PyJWT 2.15 uses a redirect-rejecting opener; older versions use urlopen.
    # Patch the network boundary while retaining real parsing and key caches.
    monkeypatch.setattr("jwt.jwks_client.urllib.request.urlopen", fetch)
    monkeypatch.setattr("jwt.jwks_client.urllib.request.OpenerDirector.open",
                        lambda _opener, *args, **kwargs: fetch(*args, **kwargs))


def stub_jwks(monkeypatch, *responses):
    fetch = Mock(side_effect=[
        response if isinstance(response, Exception) else io.BytesIO(json.dumps(response).encode())
        for response in responses
    ])
    stub_transport(monkeypatch, fetch)
    return fetch


@pytest.mark.asyncio
async def test_different_tokens_and_service_instances_share_one_jwks_fetch(monkeypatch, signing_keys):
    fetch = stub_jwks(monkeypatch, key_set(signing_keys[0]))
    first, second = service(), service()
    await asyncio.gather(
        first.resolve_bearer_token(token(signing_keys[0], jti="first")),
        second.resolve_bearer_token(token(signing_keys[0], jti="second")),
    )
    assert first._build_entra_validator() is second._build_entra_validator()
    assert fetch.call_count == 1


@pytest.mark.parametrize("change", [
    {"microsoft_tenant_id": "other"}, {"microsoft_client_id": "other"},
    {"entra_api_scope": "api://client/other"}, {"entra_api_scope": "api://other/access_as_user"},
    {"microsoft_jwks_timeout_seconds": 7.5},
])
def test_auth_configuration_isolates_validators(change):
    assert service()._build_entra_validator() is not service(**change)._build_entra_validator()


@pytest.mark.asyncio
async def test_new_signing_key_refreshes_after_cooldown(monkeypatch, signing_keys):
    fetch = stub_jwks(monkeypatch, key_set(signing_keys[0]), key_set(signing_keys[1], "key-2"))
    identity = service()
    await identity.resolve_bearer_token(token(signing_keys[0]))
    # PyJWT 2.15 bounds unknown-kid refreshes to avoid a network-fetch flood.
    with pytest.raises(AuthenticationError):
        await identity.resolve_bearer_token(token(signing_keys[1], "key-2"))
    assert fetch.call_count == 1
    client = identity._build_entra_validator().jwks_client
    client._last_successful_fetch -= client.cooldown_duration + 1
    assert (await identity.resolve_bearer_token(token(signing_keys[1], "key-2")))["id"] == "user"
    assert fetch.call_count == 2


@pytest.mark.asyncio
async def test_expired_key_set_refetches_and_rejects_removed_key(monkeypatch, signing_keys):
    fetch = stub_jwks(monkeypatch, key_set(signing_keys[0]),
                      key_set(signing_keys[1], "key-2"), key_set(signing_keys[1], "key-2"))
    identity = service()
    await identity.resolve_bearer_token(token(signing_keys[0]))
    cache = identity._build_entra_validator().jwks_client.jwk_set_cache
    cache.jwk_set_with_timestamp.timestamp -= cache.lifespan + 1
    with pytest.raises(AuthenticationError):
        await service().resolve_bearer_token(token(signing_keys[0]))
    # The expiry fetch starts a new cooldown; the removed kid cannot force
    # another immediate refresh.
    assert fetch.call_count == 2


@pytest.mark.asyncio
async def test_failed_key_fetch_returns_503_and_later_request_recovers(monkeypatch, signing_keys):
    fetch = stub_jwks(monkeypatch, URLError("temporary outage"), key_set(signing_keys[0]))
    with pytest.raises(ApplicationError) as error:
        await service().resolve_bearer_token(token(signing_keys[0]))
    assert error.value.status_code == 503
    assert (await service().resolve_bearer_token(token(signing_keys[0])))["id"] == "user"
    assert fetch.call_count == 2


@pytest.mark.asyncio
async def test_unknown_key_returns_authentication_challenge(monkeypatch, signing_keys):
    stub_jwks(monkeypatch, key_set(signing_keys[0]), key_set(signing_keys[0]))
    with pytest.raises(AuthenticationError):
        await service().resolve_bearer_token(token(signing_keys[1], "unknown-key"))


@pytest.mark.asyncio
@pytest.mark.parametrize("claims", [
    {"exp": 1}, {"aud": "other"}, {"iss": "https://untrusted.example"},
    {"tid": "other"}, {"scp": "other"}, {"azp": "other"},
])
async def test_reused_keys_still_verify_each_tokens_claims(monkeypatch, signing_keys, claims):
    fetch = stub_jwks(monkeypatch, key_set(signing_keys[0]))
    await service().resolve_bearer_token(token(signing_keys[0]))
    with pytest.raises(AuthenticationError):
        await service().resolve_bearer_token(token(signing_keys[0], **claims))
    assert fetch.call_count == 1


@pytest.mark.asyncio
async def test_reused_key_still_checks_signature(monkeypatch, signing_keys):
    fetch = stub_jwks(monkeypatch, key_set(signing_keys[0]))
    await service().resolve_bearer_token(token(signing_keys[0]))
    with pytest.raises(AuthenticationError):
        await service().resolve_bearer_token(token(signing_keys[1]))
    assert fetch.call_count == 1


@pytest.mark.asyncio
async def test_slow_key_fetch_does_not_block_event_loop(monkeypatch, signing_keys):
    entered, release = Event(), Event()
    response = json.dumps(key_set(signing_keys[0])).encode()

    def slow_fetch(*args, **kwargs):
        entered.set()
        if not release.wait(timeout=3):
            raise TimeoutError("event loop did not release key fetch")
        return io.BytesIO(response)

    stub_transport(monkeypatch, slow_fetch)
    pending = asyncio.create_task(service().resolve_bearer_token(token(signing_keys[0])))
    try:
        # This coroutine must keep running while the synchronous fetch waits.
        for _ in range(100):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert entered.is_set()
        assert not pending.done()
    finally:
        release.set()
        await pending
