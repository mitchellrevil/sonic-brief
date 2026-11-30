from __future__ import annotations

import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Optional

from azure.core.exceptions import AzureError
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.v1.router import router as api_v1_router
from .core.aiohttp_client import shutdown as aiohttp_client_shutdown
from .core.aiohttp_client import startup as aiohttp_client_startup
from .core.config import AppConfig
from .core.cosmos import CosmosService
from .core.error_handlers import register_error_handlers
from .core.health.startup_validator import StartupValidationError, StartupValidator
from .core.logging import configure_logging, get_logger
from .core.middleware import (
    InputValidationMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from .core.rate_limit import close_rate_limiter, init_rate_limiter
from .core.release import read_packaged_release
from .repositories.system_health import SystemHealthRepository
from .services.monitoring.system_health_service import SystemHealthService
from .services.storage.blob_service import StorageService
from .utils.permission_cache import get_permission_cache
from .core.telemetry import initialize_telemetry, instrument_api, shutdown_telemetry


_env_path = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_env_path, override=False)

config = AppConfig()
configure_logging(environment=config.environment)
initialize_telemetry("sonic-api")
logger = get_logger(__name__)


def configure_cors(app: FastAPI, settings: AppConfig) -> None:
    cors_origins = settings.cors_origins_list if settings.cors_origins_list else []

    if "*" in cors_origins and settings.environment.lower() in {"production", "prod"}:
        logger.critical("security.cors_wildcard_production")
        sys.exit(1)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[] if "*" in cors_origins else cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "X-Requested-With",
            "Cache-Control",
            "Connection",
            "X-Accel-Buffering",
            "X-Request-ID",
            "Idempotency-Key",
            "If-Match",
            "traceparent",
            "tracestate",
            "X-Activity-ID",
        ],
        expose_headers=[
            "ETag",
            "Cache-Control",
            "Connection",
            "X-Accel-Buffering",
            "X-Request-ID",
        ],
    )


def configure_middleware(app: FastAPI) -> None:
    dangerous_pattern = re.compile(
        r"<script[^>]*>.*?</script>|javascript:|on\w+\s*=|\.\./|\.\\\.|<\s*iframe",
        re.IGNORECASE,
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(InputValidationMiddleware, dangerous_pattern=dangerous_pattern)

    app.add_middleware(RequestContextMiddleware)
    from .core.database_cost import DatabaseCostMiddleware, cost_diagnostics_enabled
    if cost_diagnostics_enabled():
        app.add_middleware(DatabaseCostMiddleware)


def _is_test_environment() -> bool:
    """Return True when the app is running under pytest-driven test startup."""
    testing_flag = os.getenv("TESTING", "").strip().lower()
    if testing_flag in {"1", "true", "yes", "on"}:
        return True
    return bool(os.getenv("PYTEST_CURRENT_TEST"))


def configure_app_state(app: FastAPI, settings: AppConfig) -> None:
    app.state.config = settings
    app.state.permission_cache = get_permission_cache(settings)
    app.state.cosmos_service = CosmosService(settings)
    app.state.storage_service = StorageService(settings)
    app.state.system_health_service = SystemHealthService(
        SystemHealthRepository(app.state.cosmos_service)
    )

    from .repositories.announcements import AnnouncementRepository
    from .repositories.prompts import PromptRepository
    from .repositories.jobs import JobRepository
    from .repositories.users import UserRepository
    from .services.announcement_service import AnnouncementService
    from .services.auth.permission_service import PermissionService
    from .services.jobs.job_service import JobService
    from .services.jobs.reprocess_queue import AzureStorageReprocessQueue
    from .services.jobs.processing_queue import AzureStorageProcessingQueue
    from .services.prompts.prompt_store import PromptStore

    app.state.user_repository = UserRepository(
        app.state.cosmos_service,
        permission_cache=app.state.permission_cache,
    )
    app.state.prompt_store = PromptStore(PromptRepository(app.state.cosmos_service))
    app.state.processing_queue = AzureStorageProcessingQueue(settings)
    app.state.job_service = JobService(
        app.state.storage_service,
        JobRepository(app.state.cosmos_service),
        app.state.prompt_store,
        command_publisher=app.state.processing_queue,
    )
    app.state.permission_service = PermissionService(
        app.state.permission_cache,
        user_repository=app.state.user_repository,
    )
    app.state.permission_service.set_prompt_store(app.state.prompt_store)
    app.state.announcement_repository = AnnouncementRepository(app.state.cosmos_service)
    app.state.announcement_service = AnnouncementService(
        app.state.announcement_repository
    )
    app.state.reprocess_queue = AzureStorageReprocessQueue(settings)


def register_health_routes(app: FastAPI) -> None:
    packaged_release = read_packaged_release(Path(__file__).resolve().parents[1] / "release.txt")

    @app.get("/api/health/live", tags=["health"], include_in_schema=False)
    @app.get("/health/live", tags=["health"])
    async def live_health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/health/ready", tags=["health"], include_in_schema=False)
    @app.get("/health/ready", tags=["health"])
    async def ready_health() -> dict[str, str]:
        cosmos_service = app.state.cosmos_service
        if (
            hasattr(cosmos_service, "is_available")
            and not cosmos_service.is_available()
        ):
            return {"status": "degraded", "cosmos": "unavailable"}
        return {"status": "ok", "release": packaged_release}


async def initialize_cosmos(app: FastAPI) -> None:
    cosmos_service = app.state.cosmos_service
    if hasattr(cosmos_service, "is_available") and cosmos_service.is_available():
        await cosmos_service.initialize()
        from .repositories.prompts import PromptRepository
        from .services.inference_catalog_service import InferenceCatalogService

        catalog = await InferenceCatalogService(
            PromptRepository(cosmos_service)
        ).ensure_seeded()
        logger.info(
            "startup.cosmos.initialized",
            inference_catalog_version=catalog.version,
            default_model=catalog.default_model,
        )
        return
    logger.warning("startup.cosmos.unavailable")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("startup.started")

    try:
        await init_rate_limiter(config.redis_url, prefix="sonic-brief")
        await initialize_cosmos(app)
        await app.state.system_health_service.start_monitoring()

        validator = StartupValidator(app.state.cosmos_service, config)
        fail_fast = not _is_test_environment()
        try:
            validation_result = await validator.validate_all(fail_fast=fail_fast)
            if validation_result.warnings:
                logger.warning(
                    "startup.validation_warnings", count=len(validation_result.warnings)
                )
        except StartupValidationError:
            logger.critical("startup.validation_failed", exc_info=True)
            if fail_fast:
                sys.exit(1)

        await aiohttp_client_startup()

        logger.info("startup.completed")
        yield
    finally:
        logger.info("shutdown.started")
        try:
            await app.state.system_health_service.stop_monitoring()
        except RuntimeError as exc:
            logger.warning(
                "shutdown.system_health_failed",
                exc_type=type(exc).__name__,
                error=str(exc),
                exc_info=True,
            )

        try:
            await app.state.processing_queue.close()
            await app.state.reprocess_queue.close()
        except (AzureError, RuntimeError, ValueError, TypeError, OSError) as exc:
            logger.warning(
                "shutdown.reprocess_queue_failed",
                exc_type=type(exc).__name__,
                error=str(exc),
                exc_info=True,
            )

        await aiohttp_client_shutdown()

        try:
            await app.state.cosmos_service.close()
        except (AzureError, RuntimeError) as exc:
            logger.warning(
                "shutdown.cosmos_failed",
                exc_type=type(exc).__name__,
                error=str(exc),
                exc_info=True,
            )

        await close_rate_limiter()
        shutdown_telemetry()
        logger.info("shutdown.completed")


def create_app(
    settings: AppConfig = config, app_lifespan: Optional[Callable] = lifespan
) -> FastAPI:
    app = FastAPI(
        lifespan=app_lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url="/api/redoc",
        swagger_ui_oauth2_redirect_url="/api/docs/oauth2-redirect",
    )
    configure_app_state(app, settings)
    configure_cors(app, settings)
    configure_middleware(app)
    register_error_handlers(app)
    register_health_routes(app)
    app.include_router(api_v1_router)
    instrument_api(app)
    return app


app = create_app(config, lifespan)
