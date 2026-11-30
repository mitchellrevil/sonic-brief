from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from azure.core import MatchConditions
from azure.core.exceptions import ResourceModifiedError

from app.services.storage.blob_service import StorageService


def storage():
    service = StorageService.__new__(StorageService)
    service.logger = MagicMock()
    service.blob_service_client = MagicMock()
    blob = service.blob_service_client.get_container_client.return_value.get_blob_client.return_value
    blob.url = "https://storage/jobs/analysis.md"
    blob.upload_blob = AsyncMock()
    blob.get_blob_properties = AsyncMock(
        return_value=SimpleNamespace(etag='"version-1"')
    )
    stream = SimpleNamespace(
        properties=SimpleNamespace(etag='"version-1"'),
        readall=AsyncMock(return_value=b"old"),
    )
    blob.download_blob = AsyncMock(return_value=stream)
    return service, blob


@pytest.mark.asyncio
async def test_text_and_etag_come_from_same_download_without_retaining_sas():
    service, blob = storage()
    text, version = await service.download_text_with_version(
        "https://storage/jobs/analysis.md?sig=secret",
    )
    assert text == "old"
    assert version == {"path": blob.url, "etag": '"version-1"'}
    blob.get_blob_properties.assert_not_awaited()


@pytest.mark.asyncio
async def test_conditional_write_passes_original_etag_and_preserves_conflict():
    service, blob = storage()
    blob.upload_blob.side_effect = ResourceModifiedError("Changed")
    with pytest.raises(ResourceModifiedError):
        await service.replace_text_if_unchanged(
            blob.url, "new", expected_etag='"version-1"'
        )
    options = blob.upload_blob.await_args.kwargs
    assert options["etag"] == '"version-1"'
    assert options["match_condition"] == MatchConditions.IfNotModified


@pytest.mark.asyncio
async def test_missing_etag_does_not_authorise_unconditional_patch():
    service, blob = storage()
    blob.download_blob.return_value.properties.etag = None
    with pytest.raises(RuntimeError, match="version is unavailable"):
        await service.download_text_with_version(blob.url)
