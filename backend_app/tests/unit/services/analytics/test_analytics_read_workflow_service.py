from unittest.mock import AsyncMock

import pytest

from backend_app.app.core.errors.domain import ApplicationError
from backend_app.app.services.analytics.analytics_read_workflow_service import AnalyticsReadWorkflowService


@pytest.mark.asyncio
async def test_user_analytics_reads_are_cached_per_service_instance():
    analytics_service = AsyncMock()
    analytics_service.get_user_analytics_details.return_value = {"user_id": "u1", "total_sessions": 1}
    workflow = AnalyticsReadWorkflowService(analytics_service)

    first = await workflow.get_user_analytics(user_id="u1", days=30, limit=1000, offset=0)
    second = await workflow.get_user_analytics(user_id="u1", days=30, limit=1000, offset=0)

    assert first == second
    analytics_service.get_user_analytics_details.assert_awaited_once_with(
        user_id="u1",
        days=30,
        limit=1000,
        offset=0,
    )






@pytest.mark.asyncio
async def test_system_analytics_resolves_business_unit_scope():
    analytics_service = AsyncMock()
    analytics_service.get_system_analytics.return_value = {"total_users": 5}
    workflow = AnalyticsReadWorkflowService(analytics_service)

    await workflow.get_system_analytics(
        days=30,
        business_unit_id=None,
        current_user={"permission": "Editor", "business_unit_ids": ["bu-1", "bu-2"]},
    )

    analytics_service.get_system_analytics.assert_awaited_once_with(
        days=30,
        business_unit_ids=["bu-1", "bu-2"],
    )


@pytest.mark.asyncio
async def test_system_analytics_rejects_editor_without_business_units():
    analytics_service = AsyncMock()
    workflow = AnalyticsReadWorkflowService(analytics_service)

    with pytest.raises(ApplicationError) as exc:
        await workflow.get_system_analytics(
            days=30,
            business_unit_id=None,
            current_user={"permission": "Editor", "business_unit_ids": []},
        )

    assert exc.value.status_code == 403
    analytics_service.get_system_analytics.assert_not_called()
