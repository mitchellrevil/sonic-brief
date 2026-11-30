"""Local browser-test API: production routes/auth/limits, in-memory persistence.

Only synthetic data is used. No Microsoft sign-in or Azure resources are accessed.
"""

import os
from contextlib import asynccontextmanager
from unittest.mock import patch

os.environ["JWT_SECRET_KEY"] = "local-browser-regression-key-at-least-32-bytes"
os.environ["AZURE_STORAGE_ACCOUNT_URL"] = "https://teststorage.blob.core.windows.net"
os.environ["AZURE_STORAGE_KEY"] = ""
os.environ["AZURE_OPENAI_ENDPOINT"] = "https://openai.test"
os.environ["AZURE_OPENAI_KEY"] = ""

from app.core.auth import clear_resolved_auth_user_cache
from app.core.config import AppConfig
from app.core.rate_limit import close_rate_limiter, init_rate_limiter
from app.core.security import get_password_hash
from app.main import create_app
from tests.common.fakes import InMemoryCosmosFake

EMAIL = "regression@example.com"
PASSWORD = "Local-test-password-123!"


def create_test_app(*, permission: str = "User"):
    config = AppConfig(
        _env_file=None,
        jwt_secret_key="local-browser-regression-key-at-least-32-bytes",
        password_login_enabled=True,
        cors_origins="http://127.0.0.1:3111,http://localhost:3111",
    )
    cosmos = InMemoryCosmosFake()
    cosmos.config = config

    @asynccontextmanager
    async def lifespan(app):
        await clear_resolved_auth_user_cache()
        await cosmos.get_container("auth").create_item({
            "id": "regression-user", "type": "user", "email": EMAIL,
            "hashed_password": get_password_hash(PASSWORD),
            "permission": permission, "is_active": True,
            "business_unit_id": "regression-unit",
            "business_unit_ids": ["regression-unit"],
            "business_unit_names": ["Regression"],
        })
        await init_rate_limiter(None, prefix="browser-regression")
        try:
            yield
        finally:
            await close_rate_limiter()
            await clear_resolved_auth_user_cache()
            await cosmos.close()

    with patch("app.main.CosmosService", return_value=cosmos):
        app = create_app(config, app_lifespan=lifespan)

    @app.post("/__test/reset", include_in_schema=False)
    async def reset_scenario():
        # This app lives under tests and is never included in a deployment.
        await close_rate_limiter()
        await init_rate_limiter(None, prefix="browser-regression")
        await clear_resolved_auth_user_cache()
        return {"status": "ok"}

    return app
