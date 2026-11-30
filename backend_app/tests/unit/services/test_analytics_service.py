from app.repositories.activity import ActivityRepository
import asyncio
from datetime import datetime, timezone, timedelta
import pytest
from unittest.mock import AsyncMock, MagicMock

from backend_app.app.repositories.analytics import (
    AnalyticsAuditRepository,
    AnalyticsEventRepository,
    AnalyticsPromptRepository,
    AnalyticsReadRepository,
    AnalyticsUserCountRepository,
)
from backend_app.app.repositories.users import UserRepository
from backend_app.app.services.analytics.analytics_service import (
    AnalyticsService,
    resolve_prompt_category_ids_for_business_units,
)


@pytest.fixture
def mock_cosmos_service():
    cosmos = MagicMock()
    containers = {
        "analytics": MagicMock(),
        "activity": MagicMock(),
        "audit_logs": MagicMock(),
        "auth": MagicMock(),
        "prompts": MagicMock(),
    }
    cosmos.get_container = MagicMock(side_effect=lambda name: containers[name])
    cosmos.jobs_container = MagicMock()
    return cosmos


@pytest.fixture
def analytics_service(mock_cosmos_service):
    return build_analytics_service(mock_cosmos_service)


def build_analytics_service(cosmos, *, user_repository=None):
    return AnalyticsService(
        user_repository=user_repository or UserRepository(cosmos),
        analytics_read_repository=AnalyticsReadRepository(cosmos),
        analytics_event_repository=AnalyticsEventRepository(cosmos),
        activity_repository=ActivityRepository(cosmos),
        analytics_audit_repository=AnalyticsAuditRepository(cosmos),
        analytics_prompt_repository=AnalyticsPromptRepository(cosmos),
        analytics_user_count_repository=AnalyticsUserCountRepository(cosmos),
    )


@pytest.mark.asyncio
async def test_category_scope_includes_root_and_inherited_cpc_category():
    prompt_repository = MagicMock()
    prompt_repository.is_available.return_value = True
    prompt_repository.list_category_ids_for_business_units = AsyncMock(return_value=["cpc"])

    resolved = await resolve_prompt_category_ids_for_business_units(
        prompt_repository,
        ["children-services"],
        MagicMock(),
    )

    assert resolved == ["children-services", "cpc"]


@pytest.mark.asyncio
async def test_track_job_event_returns_id_when_analytics_missing():
    cosmos = MagicMock()
    cosmos.get_container = MagicMock(side_effect=RuntimeError("analytics unavailable"))
    svc = build_analytics_service(cosmos)

    res = await svc.track_job_event('j1', 'u1', 'job_uploaded', metadata={'audio_duration_seconds': 60})
    assert isinstance(res, str)


@pytest.mark.asyncio
async def test_get_user_analytics_returns_empty_stats_when_records_unavailable():
    cosmos = MagicMock()
    svc = build_analytics_service(cosmos)
    svc._analytics_records_available = False

    out = await svc.get_user_analytics('u1', days=1)

    assert out['analytics']['transcription_stats']['total_jobs'] == 0
    assert out['analytics']['transcription_stats']['total_minutes'] == 0.0


@pytest.mark.asyncio
async def test_get_user_analytics_details_uses_timestamp_fields():
    cosmos = MagicMock()

    svc = build_analytics_service(cosmos)
    svc.analytics_reads.count_user_analytics_records = AsyncMock(return_value=2)
    svc.analytics_reads.list_user_analytics_records = AsyncMock(return_value=[
        {"id": "rec-1", "timestamp": "2024-01-02T00:00:00Z", "audio_duration_minutes": 5},
        {"id": "rec-2", "timestamp": "2024-01-01T00:00:00Z", "audio_duration_minutes": 7},
    ])
    out = await svc.get_user_analytics_details(user_id='u1', days=1, limit=10, offset=0)

    assert out['total'] == 2
    assert out['analytics']['total_jobs'] == 2
    assert out['items'][0]['id'] == 'rec-1'


@pytest.mark.asyncio
async def test_track_job_event_with_analytics_repository_calls_create():
    cosmos = MagicMock()
    analytics_records = MagicMock()
    analytics_records.create_item = AsyncMock(return_value=None)
    cosmos.get_container = MagicMock(return_value=analytics_records)

    svc = build_analytics_service(cosmos)
    res = await svc.track_job_event('job1', 'u1', 'job_uploaded', metadata={'audio_duration_seconds': 60, 'file_name': 'f'})
    assert isinstance(res, str)
    assert analytics_records.create_item.called


@pytest.mark.asyncio
async def test_get_user_analytics_with_analytics_repository():
    # analytics repository path
    items = [{'audio_duration_minutes': 1}, {'audio_duration_seconds': 120}]
    class C:
        def query_items(self, query=None, parameters=None):
            async def it():
                for x in items:
                    yield x
            return it()

    cosmos = MagicMock()
    cosmos.get_container = MagicMock(return_value=C())
    svc = build_analytics_service(cosmos)
    out = await svc.get_user_analytics('u1', days=1)
    assert out['analytics']['transcription_stats']['total_jobs'] >= 1






class TestGetSystemAnalytics:
    @pytest.mark.asyncio
    async def test_display_contacts_preserve_email_preferred_name_and_missing_user_fallback(self, analytics_service):
        users = MagicMock()
        users.get_contact_details = AsyncMock(return_value={
            'u1': {'email': 'primary@example.com', 'preferred_username': 'ignored@example.com'},
            'u2': {'preferred_username': 'preferred@example.com'},
        })
        analytics_service.user_repository = users
        assert await analytics_service._resolve_user_emails(['u1', 'u2', 'missing']) == {
            'u1': 'primary@example.com', 'u2': 'preferred@example.com', 'missing': 'missing',
        }
        users.get_by_id.assert_not_called()

    @pytest.mark.asyncio
    async def test_unavailable_contact_batch_retains_individual_point_read_fallback(self, analytics_service):
        users = MagicMock()
        users.get_contact_details = AsyncMock(side_effect=RuntimeError('Query unavailable'))
        async def read(user_id):
            if user_id == 'u1':
                return {'email': 'user@example.com'}
            raise RuntimeError('Read unavailable')
        users.get_by_id = AsyncMock(side_effect=read)
        analytics_service.user_repository = users
        assert await analytics_service._resolve_user_emails(['u1', 'missing']) == {
            'u1': 'user@example.com', 'missing': 'missing',
        }

    @pytest.mark.asyncio
    async def test_get_system_analytics_success(self, analytics_service, mock_cosmos_service):
        async def async_iter(items):
            for item in items:
                yield item

        mock_cosmos_service.get_container("analytics").query_items.return_value = async_iter([
            {"id": "1", "audio_duration_minutes": 10, "user_id": "u1", "timestamp": "2023-01-01T00:00:00Z"}
        ])
        
        # Mock sessions container for active users
        mock_cosmos_service.get_container("activity").query_items.return_value = async_iter(["u1"])

        result = await analytics_service.get_system_analytics()
        
        assert result["analytics"]["total_minutes"] == 10.0
        assert result["analytics"]["total_jobs"] == 1
        # Removed generated_at assertion

class TestGetRecentJobs:
    @pytest.mark.asyncio
    async def test_get_recent_jobs_success(self, analytics_service, mock_cosmos_service):
        async def async_iter(items):
            for item in items:
                yield item

        # get_recent_jobs uses analytics repository records
        mock_cosmos_service.get_container("analytics").query_items.return_value = async_iter([
            {"id": "job1", "created_at": "2023-01-01T00:00:00Z"}
        ])

        result = await analytics_service.get_recent_jobs()
        
        assert len(result) == 1
        assert result[0]["id"] == "job1"

