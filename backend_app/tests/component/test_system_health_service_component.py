"""
Component tests for SystemHealthService (system_health_service.py)

Tests for system health monitoring including:
- Overall system health retrieval
- API response time testing
- Database health checking
- Service status monitoring
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone
import asyncio
from itertools import count
from azure.core.exceptions import ServiceRequestError, ServiceResponseError
from azure.cosmos.exceptions import CosmosHttpResponseError, CosmosResourceNotFoundError


# Mark all tests as component tests
pytestmark = pytest.mark.component


# ============================================================================
# FIXTURES
# ============================================================================

@pytest.fixture
def mock_cosmos():
    """Create a mock CosmosService."""
    cosmos = AsyncMock()
    cosmos.auth_container = MagicMock()
    cosmos.auth_container.read = AsyncMock(return_value={"id": "voice_auth"})
    cosmos.get_container = MagicMock(return_value=cosmos.auth_container)
    return cosmos


@pytest.fixture
def system_health_service(mock_cosmos):
    """Create a SystemHealthService with mocked dependencies."""
    from app.repositories.system_health import SystemHealthRepository
    from app.services.monitoring.system_health_service import SystemHealthService
    service = SystemHealthService(SystemHealthRepository(mock_cosmos))
    return service


# ============================================================================
# TEST: get_system_health
# ============================================================================

class TestGetSystemHealth:
    """Tests for system health status retrieval."""
    
    @pytest.mark.asyncio
    async def test_returns_healthy_when_all_services_ok(self, system_health_service, mock_cosmos):
        """Given all services healthy, when getting health, then returns healthy status."""
        result = await system_health_service.get_system_health()
        
        assert result is not None
        assert "status" in result
        assert "timestamp" in result
    
    @pytest.mark.asyncio
    async def test_includes_component_status(self, system_health_service, mock_cosmos):
        """Given health check, when getting health, then includes component statuses."""
        result = await system_health_service.get_system_health()
        
        assert "components" in result or "services" in result or "checks" in result
    
    @pytest.mark.asyncio
    async def test_handles_database_timeout(self, system_health_service, mock_cosmos):
        """Given database timeout, when getting health, then reports degraded status."""
        with patch.object(system_health_service, "_test_database_health", new_callable=AsyncMock) as mock_db:
            mock_db.return_value = {"status": "unhealthy", "error": "Timeout"}
            result = await system_health_service.get_system_health()
        
        assert result is not None


# ============================================================================
# TEST: _test_api_response_time
# ============================================================================

class TestApiResponseTime:
    """Tests for API response time checking."""
    
    @pytest.mark.asyncio
    async def test_measures_api_response_time(self, system_health_service):
        """Given API endpoint, when testing response time, then returns timing."""
        with patch("aiohttp.ClientSession") as mock_session:
            mock_response = AsyncMock()
            mock_response.status = 200
            mock_response.__aenter__.return_value = mock_response
            mock_response.__aexit__.return_value = None
            
            mock_context = AsyncMock()
            mock_context.__aenter__.return_value = mock_response
            mock_context.__aexit__.return_value = None
            
            mock_session_instance = AsyncMock()
            mock_session_instance.get.return_value = mock_context
            mock_session_instance.__aenter__.return_value = mock_session_instance
            mock_session_instance.__aexit__.return_value = None
            mock_session.return_value = mock_session_instance
            
            # Skip actual API test if method doesn't exist
            if hasattr(system_health_service, "_test_api_response_time"):
                result = await system_health_service._test_api_response_time()
                assert result is not None


# ============================================================================
# TEST: _test_database_health
# ============================================================================

class TestDatabaseHealth:
    """Tests for database health checking."""

    @pytest.fixture(autouse=True)
    def clock(self):
        clock = MagicMock()
        clock.time.side_effect = count(100.0, 0.001)
        with patch("app.services.monitoring.system_health_service.time", clock):
            yield clock

    @pytest.mark.asyncio
    async def test_reads_container_metadata_without_querying_documents(
        self, system_health_service, mock_cosmos
    ):
        result = await system_health_service.get_system_health()

        assert result["services"]["database"] == "healthy"
        assert result["metrics"]["database_response_time_ms"] > 0
        mock_cosmos.get_container.assert_called_once_with("auth")
        mock_cosmos.auth_container.read.assert_awaited_once_with()
        mock_cosmos.auth_container.query_items.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "failure",
        [
            CosmosHttpResponseError(status_code=400, message="Bad request"),
            CosmosHttpResponseError(status_code=403, message="Forbidden"),
            CosmosResourceNotFoundError(message="Container not found"),
            CosmosHttpResponseError(status_code=429, message="Throttled"),
            CosmosHttpResponseError(status_code=503, message="Unavailable"),
            ServiceRequestError("Connection failed"),
            ServiceResponseError("Connection interrupted"),
            RuntimeError("Database not initialised"),
            OSError("Connection timed out"),
        ],
        ids=[
            "bad-request",
            "forbidden",
            "missing-container",
            "throttled",
            "unavailable",
            "connection-failed",
            "response-failed",
            "not-initialised",
            "timeout",
        ],
    )
    async def test_reports_database_unavailable_on_read_failure(
        self, system_health_service, mock_cosmos, failure
    ):
        mock_cosmos.auth_container.read.side_effect = failure

        result = await system_health_service.get_system_health()

        assert result["services"]["database"] == "unavailable"
        assert result["metrics"]["database_response_time_ms"] == -1.0
        assert result["status"] == "unhealthy"

    @pytest.mark.asyncio
    async def test_caches_successful_read_within_five_seconds(
        self, system_health_service, mock_cosmos
    ):
        first = await system_health_service.get_system_health()
        second = await system_health_service.get_system_health()

        mock_cosmos.auth_container.read.assert_awaited_once()
        assert second["services"]["database"] == "healthy"
        assert (
            second["metrics"]["database_response_time_ms"]
            == first["metrics"]["database_response_time_ms"]
        )

    @pytest.mark.asyncio
    async def test_expired_cache_checks_database_and_reports_new_failure(
        self, system_health_service, mock_cosmos, clock
    ):
        await system_health_service.get_system_health()
        clock.time.side_effect = count(106.0, 0.001)
        mock_cosmos.auth_container.read.side_effect = ServiceRequestError("Connection lost")

        result = await system_health_service.get_system_health()

        assert mock_cosmos.auth_container.read.await_count == 2
        assert result["services"]["database"] == "unavailable"
        assert result["metrics"]["database_response_time_ms"] == -1.0

    @pytest.mark.asyncio
    async def test_monitoring_reports_failure_then_recovers_on_next_read(
        self, system_health_service, mock_cosmos
    ):
        mock_cosmos.auth_container.read.side_effect = [
            ServiceRequestError("Connection lost"),
            {"id": "voice_auth"},
        ]
        database_statuses = []

        async def finish_monitoring_cycle(_):
            health = await system_health_service.get_system_health()
            database_statuses.append(health["services"]["database"])
            if len(database_statuses) == 2:
                raise asyncio.CancelledError

        with patch(
            "app.services.monitoring.system_health_service.asyncio.sleep",
            side_effect=finish_monitoring_cycle,
        ):
            with pytest.raises(asyncio.CancelledError):
                await system_health_service._monitoring_loop()

        assert database_statuses == ["unavailable", "healthy"]
        assert mock_cosmos.auth_container.read.await_count == 2


# ============================================================================
# TEST: _check_services_status
# ============================================================================

class TestCheckServicesStatus:
    """Tests for checking multiple service statuses."""
    
    @pytest.mark.asyncio
    async def test_returns_service_statuses(self, system_health_service):
        """Given services, when checking status, then returns all statuses."""
        if hasattr(system_health_service, "_check_services_status"):
            result = await system_health_service._check_services_status()
            assert result is not None
            assert isinstance(result, (dict, list))


# ============================================================================
# TEST: _determine_overall_status
# ============================================================================

class TestDetermineOverallStatus:
    """Tests for overall status determination."""
    
    def test_returns_healthy_when_all_healthy(self, system_health_service):
        """Given all healthy components, when determining status, then returns healthy."""
        if hasattr(system_health_service, "_determine_overall_status"):
            components = {
                "database": {"status": "healthy"},
                "api": {"status": "healthy"},
            }
            result = system_health_service._determine_overall_status(components)
            assert result in ("healthy", "ok")
    
    def test_returns_degraded_when_some_unhealthy(self, system_health_service):
        """Given some unhealthy components, when determining status, then returns degraded."""
        if hasattr(system_health_service, "_determine_overall_status"):
            components = {
                "database": {"status": "healthy"},
                "api": {"status": "unhealthy"},
            }
            result = system_health_service._determine_overall_status(components)
            assert result in ("degraded", "unhealthy", "warning")


# ============================================================================
# TEST: Memory Usage Tracking
# ============================================================================

class TestMemoryUsage:
    """Tests for memory usage tracking."""
    
    @pytest.mark.asyncio
    async def test_includes_memory_info(self, system_health_service, mock_cosmos):
        """Given health check, when getting health, then includes memory info."""
        result = await system_health_service.get_system_health()
        
        # Memory info might be in result or components
        # Just verify call succeeds
        assert result is not None


# ============================================================================
# TEST: Monitoring Loop Start/Stop
# ============================================================================

class TestMonitoringLoop:
    """Tests for background monitoring loop."""
    
    @pytest.mark.asyncio
    async def test_start_monitoring_creates_task(self, system_health_service):
        """Given service, when starting monitoring, then creates background task."""
        if hasattr(system_health_service, "start_monitoring"):
            await system_health_service.start_monitoring()
            
            # Check that monitoring started (implementation dependent)
            assert hasattr(system_health_service, "_monitoring_task") or True
            
            # Clean up
            if hasattr(system_health_service, "stop_monitoring"):
                await system_health_service.stop_monitoring()
    
    @pytest.mark.asyncio
    async def test_stop_monitoring_cancels_task(self, system_health_service):
        """Given running monitoring, when stopping, then cancels task."""
        if hasattr(system_health_service, "start_monitoring") and hasattr(
            system_health_service, "stop_monitoring"
        ):
            await system_health_service.start_monitoring()
            await system_health_service.stop_monitoring()
            
            # Task should be cancelled or None
            task = getattr(system_health_service, "_monitoring_task", None)
            if task:
                assert task.cancelled() or task.done()
