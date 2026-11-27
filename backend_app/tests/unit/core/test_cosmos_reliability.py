from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.cosmos import COSMOS_MAX_HEADER_SIZE, CosmosAioHttpTransport, CosmosService
from app.repositories.activity import ActivityRepository


def _async_items(items):
    async def iterator():
        for item in items:
            yield item

    return iterator()


@pytest.mark.asyncio
async def test_cosmos_transport_raises_aiohttp_header_limits_and_owns_session():
    transport = CosmosAioHttpTransport(session_owner=True)

    await transport.open()
    session = transport.session

    assert session is not None
    assert session._max_line_size == COSMOS_MAX_HEADER_SIZE == 32768
    assert session._max_field_size == COSMOS_MAX_HEADER_SIZE == 32768
    assert not session.closed

    await transport.close()

    assert session.closed
    assert transport.session is None


@pytest.mark.asyncio
async def test_cosmos_service_supplies_owned_custom_transport():
    config = MagicMock()
    config.cosmos_endpoint = "https://test.documents.azure.com:443/"
    config.cosmos_key = "test-key"
    config.cosmos_database = "test-db"
    client = MagicMock()
    client.get_database_client.return_value = MagicMock()
    client.close = AsyncMock()

    with patch("app.core.cosmos.AsyncCosmosClient", return_value=client) as client_type:
        service = CosmosService(config)
        await service.initialize()

    transport = client_type.call_args.kwargs["transport"]
    assert isinstance(transport, CosmosAioHttpTransport)
    assert transport._session_owner is True


@pytest.mark.asyncio
async def test_activity_rows_bounds_page_size_to_result_limit():
    container = MagicMock()
    container.query_items.return_value = _async_items([{"id": "event-1"}])
    cosmos = MagicMock()
    cosmos.get_container.return_value = container

    rows = await ActivityRepository(cosmos).rows(
        kind="event",
        start="2026-01-01T00:00:00Z",
        end="2026-01-02T00:00:00Z",
        limit=25,
    )

    assert rows == [{"id": "event-1"}]
    call = container.query_items.call_args.kwargs
    assert call["max_item_count"] == 25
    assert "SELECT TOP 25 *" in call["query"]


@pytest.mark.asyncio
async def test_activity_rows_caps_unbounded_page_size():
    container = MagicMock()
    container.query_items.return_value = _async_items([])
    cosmos = MagicMock()
    cosmos.get_container.return_value = container

    await ActivityRepository(cosmos).rows(
        kind="daily",
        start="2026-01-01",
        end="2026-01-02",
    )

    assert container.query_items.call_args.kwargs["max_item_count"] == 1000
