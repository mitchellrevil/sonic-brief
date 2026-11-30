from app.repositories.activity import ActivityRepository
from unittest.mock import MagicMock

import pytest
from azure.cosmos.exceptions import CosmosResourceNotFoundError

from app.repositories.analytics import (
    AnalyticsAuditRepository,
    AnalyticsPromptExportRepository,
    AnalyticsPromptRepository,
    AnalyticsReadRepository,
    AnalyticsUserCountRepository,
)


def _async_items(items):
    async def iterator():
        for item in items:
            yield item

    return iterator()




def _read_repository_with_container(container):
    cosmos = MagicMock()
    cosmos.get_container.return_value = container
    return AnalyticsReadRepository(cosmos)


def _audit_repository_with_container(container):
    cosmos = MagicMock()
    cosmos.get_container.return_value = container
    return AnalyticsAuditRepository(cosmos)


def _prompt_repository_with_container(container):
    cosmos = MagicMock()
    cosmos.get_container.return_value = container
    return AnalyticsPromptRepository(cosmos)


def _prompt_export_repository_with_container(container):
    cosmos = MagicMock()
    cosmos.get_container.return_value = container
    return AnalyticsPromptExportRepository(cosmos)


def _user_count_repository_with_container(container):
    cosmos = MagicMock()
    cosmos.get_container.return_value = container
    return AnalyticsUserCountRepository(cosmos)


def test_read_repository_reports_unavailable_for_expected_container_failure():
    cosmos = MagicMock()
    cosmos.get_container.side_effect = ValueError("bad container config")

    assert AnalyticsReadRepository(cosmos).is_available() is False


def test_read_repository_propagates_unexpected_container_failure():
    cosmos = MagicMock()
    cosmos.get_container.side_effect = AssertionError("test bug")

    with pytest.raises(AssertionError, match="test bug"):
        AnalyticsReadRepository(cosmos).is_available()










@pytest.mark.asyncio
async def test_get_latest_transcription_timestamp_prefers_timestamp():
    container = MagicMock()
    container.query_items.return_value = _async_items([
        {"id": "a1", "timestamp": "2024-01-02T00:00:00Z", "created_at": "2024-01-01T00:00:00Z"}
    ])

    result = await _read_repository_with_container(container).get_latest_transcription_timestamp()

    assert result == "2024-01-02T00:00:00Z"
    call_kwargs = container.query_items.call_args.kwargs
    assert "ORDER BY c.timestamp DESC" in call_kwargs["query"]
    assert call_kwargs["partition_key"] == "transcription_analytics"


@pytest.mark.asyncio
async def test_list_user_transcription_records_filters_user_and_window():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"id": "a1"}])

    result = await _read_repository_with_container(container).list_user_transcription_records(
        user_id="user-1",
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
    )

    assert result == [{"id": "a1"}]
    call_kwargs = container.query_items.call_args.kwargs
    assert "c.type = 'transcription_analytics'" in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@user_id", "value": "user-1"},
        {"name": "@start_time", "value": "2024-01-01T00:00:00+00:00"},
        {"name": "@end_time", "value": "2024-01-02T00:00:00+00:00"},
    ]


@pytest.mark.asyncio
async def test_list_user_duration_records_filters_to_duration_records():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"id": "a1", "audio_duration_seconds": 60}])

    result = await _read_repository_with_container(container).list_user_duration_records(
        user_id="user-1",
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
    )

    assert result == [{"id": "a1", "audio_duration_seconds": 60}]
    call_kwargs = container.query_items.call_args.kwargs
    assert "IS_DEFINED(c.audio_duration_minutes)" in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@user_id", "value": "user-1"},
        {"name": "@start_date", "value": "2024-01-01T00:00:00+00:00"},
        {"name": "@end_date", "value": "2024-01-02T00:00:00+00:00"},
    ]


@pytest.mark.asyncio
async def test_count_user_analytics_records_counts_user_window():
    container = MagicMock()
    container.query_items.return_value = _async_items([3])

    result = await _read_repository_with_container(container).count_user_analytics_records(
        user_id="user-1",
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
    )

    assert result == 3
    call_kwargs = container.query_items.call_args.kwargs
    assert "SELECT VALUE COUNT(1)" in call_kwargs["query"]
    assert "IS_DEFINED(c.created_at)" in call_kwargs["query"]


@pytest.mark.asyncio
async def test_list_user_analytics_records_reads_user_window():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"id": "a1"}])

    result = await _read_repository_with_container(container).list_user_analytics_records(
        user_id="user-1",
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
    )

    assert result == [{"id": "a1"}]
    call_kwargs = container.query_items.call_args.kwargs
    assert call_kwargs["query"].startswith("SELECT * FROM c")
    assert call_kwargs["parameters"] == [
        {"name": "@user_id", "value": "user-1"},
        {"name": "@start_time", "value": "2024-01-01T00:00:00+00:00"},
        {"name": "@end_time", "value": "2024-01-02T00:00:00+00:00"},
    ]


@pytest.mark.asyncio
async def test_list_user_audit_logs_scopes_user_cutoff_and_limit():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"id": "audit-1"}])

    result = await _audit_repository_with_container(container).list_user_audit_logs(
        user_id="user-1",
        cutoff_time_iso="2024-01-01T00:00:00+00:00",
        limit=25,
    )

    assert result == [{"id": "audit-1"}]
    call_kwargs = container.query_items.call_args.kwargs
    assert "c.type = 'audit'" in call_kwargs["query"]
    assert "ORDER BY c.timestamp DESC" in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@user_id", "value": "user-1"},
        {"name": "@cutoff_time", "value": "2024-01-01T00:00:00+00:00"},
        {"name": "@limit", "value": 25},
    ]


@pytest.mark.asyncio
async def test_list_system_analytics_records_filters_window_without_categories():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"id": "analytics-1"}])

    result = await _read_repository_with_container(container).list_system_analytics_records(
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
    )

    assert result == [{"id": "analytics-1"}]
    call_kwargs = container.query_items.call_args.kwargs
    assert "c.timestamp >= @start" in call_kwargs["query"]
    assert call_kwargs["max_item_count"] == 1000
    assert call_kwargs["query"].startswith("SELECT * FROM c")
    assert "c.created_at" in call_kwargs["query"]
    assert "prompt_category_id IN" not in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@start", "value": "2024-01-01T00:00:00+00:00"},
        {"name": "@end", "value": "2024-01-02T00:00:00+00:00"},
    ]


@pytest.mark.asyncio
async def test_list_system_analytics_records_filters_prompt_categories():
    container = MagicMock()
    container.query_items.return_value = _async_items([])

    await _read_repository_with_container(container).list_system_analytics_records(
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
        prompt_category_ids=["cat-b", "cat-a"],
    )

    call_kwargs = container.query_items.call_args.kwargs
    assert "c.prompt_category_id IN (@prompt_category_0, @prompt_category_1)" in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@start", "value": "2024-01-01T00:00:00+00:00"},
        {"name": "@end", "value": "2024-01-02T00:00:00+00:00"},
        {"name": "@prompt_category_0", "value": "cat-a"},
        {"name": "@prompt_category_1", "value": "cat-b"},
    ]


@pytest.mark.asyncio
async def test_list_prompt_usage_records_filters_window_and_prompt_categories():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"prompt_subcategory_id": "sub-1"}])

    result = await _read_repository_with_container(container).list_prompt_usage_records(
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
        prompt_category_ids=["cat-b", "cat-a"],
    )

    assert result == [{"prompt_subcategory_id": "sub-1"}]
    call_kwargs = container.query_items.call_args.kwargs
    assert "IS_DEFINED(c.prompt_subcategory_id)" in call_kwargs["query"]
    assert "c.prompt_category_id IN (@prompt_category_0, @prompt_category_1)" in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@start_time", "value": "2024-01-01T00:00:00+00:00"},
        {"name": "@end_time", "value": "2024-01-02T00:00:00+00:00"},
        {"name": "@prompt_category_0", "value": "cat-a"},
        {"name": "@prompt_category_1", "value": "cat-b"},
    ]


@pytest.mark.asyncio
async def test_list_prompt_usage_records_empty_prompt_categories_skips_query():
    container = MagicMock()

    result = await _read_repository_with_container(container).list_prompt_usage_records(
        start_time_iso="2024-01-01T00:00:00+00:00",
        end_time_iso="2024-01-02T00:00:00+00:00",
        prompt_category_ids=[],
    )

    assert result == []
    container.query_items.assert_not_called()


@pytest.mark.asyncio
async def test_get_category_names_batches_unique_ids_and_preserves_missing_name_fallback():
    container = MagicMock()
    container.query_items.return_value = _async_items([
        {"id": "cat-b"}, {"id": "cat-a", "name": "Archived category"},
    ])

    result = await _prompt_repository_with_container(container).get_category_names(
        ["cat-a", "cat-a", "cat-b", "missing", ""]
    )

    assert result == {"cat-a": "Archived category", "cat-b": "cat-b"}
    assert container.query_items.call_count == 1
    first_call = container.query_items.call_args_list[0].kwargs
    assert [p["value"] for p in first_call["parameters"]] == ["cat-a", "cat-b", "missing"]
    assert "c.id IN (@id_0, @id_1, @id_2)" in first_call["query"]


@pytest.mark.asyncio
async def test_get_category_names_preserves_all_ids_across_bounded_batches():
    container = MagicMock()
    def query_items(*, query, parameters):
        assert len(parameters) <= 100
        return _async_items([{"id": p["value"], "name": p["value"]} for p in parameters])
    container.query_items.side_effect = query_items
    ids = [f"category-{i}" for i in range(205)]
    result = await _prompt_repository_with_container(container).get_category_names(ids)
    assert result == {category_id: category_id for category_id in ids}
    assert container.query_items.call_count == 3


@pytest.mark.asyncio
async def test_get_category_names_empty_skips_database():
    container = MagicMock()
    assert await _prompt_repository_with_container(container).get_category_names([]) == {}
    container.query_items.assert_not_called()


@pytest.mark.asyncio
async def test_list_category_ids_for_business_units_includes_inherited_descendants():
    container = MagicMock()
    container.query_items.return_value = _async_items([
        {"id": "bu-1"},
        {"id": "cat-direct", "business_unit_id": "bu-1"},
        {"id": "cat-inherited", "parent_category_id": "bu-1"},
        {"id": "cat-nested", "parent_category_id": "cat-inherited"},
        {"id": "cat-other", "business_unit_id": "bu-2"},
        {"id": "cat-cycle-a", "parent_category_id": "cat-cycle-b"},
        {"id": "cat-cycle-b", "parent_category_id": "cat-cycle-a"},
    ])

    result = await _prompt_repository_with_container(container).list_category_ids_for_business_units(
        ["bu-1", "bu-1"]
    )

    assert result == ["bu-1", "cat-direct", "cat-inherited", "cat-nested"]
    call_kwargs = container.query_items.call_args.kwargs
    assert "c.type IN ('prompt_category', 'deleted_prompt_category')" in call_kwargs["query"]
    assert "c.parent_category_id" in call_kwargs["query"]
    assert call_kwargs["parameters"] is None


@pytest.mark.asyncio
async def test_get_subcategory_name_map_returns_named_prompts():
    container = MagicMock()
    container.query_items.return_value = _async_items([
        {"id": "sub-1", "name": "Prompt One"},
        {"id": "sub-2"},
        {"name": "Missing ID"},
    ])

    result = await _prompt_export_repository_with_container(container).get_subcategory_name_map()

    assert result == {"sub-1": "Prompt One"}
    call_kwargs = container.query_items.call_args.kwargs
    assert "SELECT c.id, c.name" in call_kwargs["query"]




@pytest.mark.asyncio
async def test_count_users_without_business_unit_filter_counts_all_users():
    container = MagicMock()
    container.query_items.return_value = _async_items([7])

    result = await _user_count_repository_with_container(container).count_users()

    assert result == 7
    assert container.query_items.call_args.kwargs == {
        "query": "SELECT VALUE COUNT(1) FROM c",
        "parameters": None,
    }


@pytest.mark.asyncio
async def test_count_users_filters_multiple_business_units():
    container = MagicMock()
    container.query_items.return_value = _async_items([3])

    result = await _user_count_repository_with_container(container).count_users(["bu-a", "bu-b"])

    assert result == 3
    call_kwargs = container.query_items.call_args.kwargs
    assert "ARRAY_CONTAINS(c.business_unit_ids, @bu_0)" in call_kwargs["query"]
    assert "ARRAY_CONTAINS(c.business_unit_ids, @bu_1)" in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@bu_0", "value": "bu-a"},
        {"name": "@bu_1", "value": "bu-b"},
    ]


@pytest.mark.asyncio
async def test_list_recent_jobs_applies_prompt_filter_and_limit():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"id": "job-1"}])

    result = await _read_repository_with_container(container).list_recent_jobs(
        limit=5,
        prompt_id="prompt-1",
    )

    assert result == [{"id": "job-1"}]
    call_kwargs = container.query_items.call_args.kwargs
    assert "c.type = 'job'" in call_kwargs["query"]
    assert "c.prompt_id = @prompt_id" in call_kwargs["query"]
    assert "ORDER BY c.created_at DESC" in call_kwargs["query"]
    assert call_kwargs["parameters"] == [
        {"name": "@prompt_id", "value": "prompt-1"},
        {"name": "@offset", "value": 0},
        {"name": "@limit", "value": 5},
    ]
