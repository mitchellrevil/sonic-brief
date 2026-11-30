import copy
from unittest.mock import AsyncMock, MagicMock
import pytest
from azure.cosmos.exceptions import CosmosResourceExistsError
from app.services.jobs.job_service import JobService
from app.services.jobs.reprocess_queue import ReprocessQueueError
from app.core.errors.domain import ApplicationError


@pytest.mark.asyncio
@pytest.mark.parametrize("upload_method", ["blob", "multipart", "direct_submission"])
async def test_persistence_precedes_publication(upload_method, tmp_path):
    events = []
    storage = MagicMock()
    storage.verify_blob_exists = AsyncMock(return_value=100)
    storage.upload_file = AsyncMock(
        return_value="https://account.blob.core.windows.net/recordings/file.wav"
    )
    repo = MagicMock()
    repo.get_by_id = AsyncMock(return_value=None)

    async def persist(job):
        assert job["status"] == "queued"
        assert job["processing_workflow"] == "mixed_files_v1"
        source, = job["documents"]
        assert (source["source_id"], source["file_path"], source["status"]) == ("D1", job["file_path"], "uploaded")
        events.append("persist")
        return copy.deepcopy(job)

    repo.create = AsyncMock(side_effect=persist)
    publisher = AsyncMock()

    async def publish(command):
        events.append("publish")
        assert command == {
            "schema_version": 1,
            "job_id": repo.create.call_args.args[0]["id"],
            "generation": repo.create.call_args.args[0]["processing_generation"],
        }

    publisher.publish.side_effect = publish
    service = JobService(storage, repo, command_publisher=publisher)
    service.enrich_job_file_urls = AsyncMock(
        side_effect=lambda job: events.append("enrich")
    )
    if upload_method == "blob":
        await service.create_job_from_blob(
            storage.upload_file.return_value, "file.wav", {"id": "owner"}
        )
    elif upload_method == "multipart":
        await service.upload_and_create_job("file.wav", "file.wav", {"id": "owner"})
    else:
        file = tmp_path / "file.wav"
        file.write_bytes(b"audio")
        storage.upload_file.side_effect = lambda *args, stable_blob_name: (
            f"https://account.blob.core.windows.net/recordings/{stable_blob_name}"
        )
        await service.upload_and_create_direct_submission(
            str(file), "file.wav", {"id": "owner"},
            "https://account.blob.core.windows.net/recordings/direct/owner/file.wav",
        )
    assert events == ["persist", "publish", "enrich"]


@pytest.mark.asyncio
async def test_publication_retry_reuses_persisted_job():
    storage = MagicMock()
    storage.verify_blob_exists = AsyncMock(return_value=100)
    repo = MagicMock()
    saved = {}

    async def persist(job):
        if saved:
            raise CosmosResourceExistsError(status_code=409)
        saved.update(copy.deepcopy(job))
        return copy.deepcopy(saved)

    repo.create = AsyncMock(side_effect=persist)
    repo.get_by_id = AsyncMock(side_effect=lambda job_id: copy.deepcopy(saved))
    publisher = AsyncMock()
    publisher.publish.side_effect = [ReprocessQueueError("unavailable"), None]
    service = JobService(storage, repo, command_publisher=publisher)
    service.enrich_job_file_urls = AsyncMock()
    args = (
        "https://account.blob.core.windows.net/recordings/file.wav",
        "file.wav",
        {"id": "owner"},
    )
    with pytest.raises(ApplicationError) as failure:
        await service.create_job_from_blob(*args)
    assert failure.value.status_code == 503
    result = await service.create_job_from_blob(*args)
    assert result["status"] == "queued"
    assert result["id"] == saved["id"]
    assert publisher.publish.await_args_list[0] == publisher.publish.await_args_list[1]
    repo.get_by_id.assert_awaited_once_with(saved["id"])


@pytest.mark.asyncio
async def test_database_failure_cannot_publish():
    storage = MagicMock()
    storage.verify_blob_exists = AsyncMock(return_value=100)
    repo = MagicMock()
    repo.create = AsyncMock(side_effect=RuntimeError("database unavailable"))
    publisher = AsyncMock()
    service = JobService(storage, repo, command_publisher=publisher)
    with pytest.raises(RuntimeError):
        await service.create_job_from_blob(
            "https://account.blob.core.windows.net/recordings/file.wav",
            "file.wav",
            {"id": "owner"},
        )
    publisher.publish.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("type", "other"),
        ("deleted", True),
        ("user_id", "another-owner"),
        ("direct_upload_source_blob_url", "https://other/source.wav"),
        ("direct_upload_server_blob_name", "recordings/client-writable.wav"),
    ],
)
async def test_direct_submission_rejects_existing_job_with_mismatched_identity(
    field, value
):
    source_url = "https://account.blob.core.windows.net/recordings/direct/owner/file.wav"
    owner = {"id": "owner"}
    job_id = JobService._direct_submission_job_id(owner["id"], source_url)
    blob_name = f"direct-completions/{job_id}/file.wav"
    existing = {
        "id": job_id,
        "type": "job",
        "user_id": owner["id"],
        "deleted": False,
        "file_name": "file.wav",
        "file_path": f"https://account.blob.core.windows.net/recordings/{blob_name}",
        "direct_upload_source_blob_url": source_url,
        "direct_upload_server_blob_name": blob_name,
        "status": "uploaded",
    }
    existing[field] = value
    storage = MagicMock()
    repository = MagicMock()
    repository.get_by_id = AsyncMock(return_value=existing)
    publisher = AsyncMock()
    service = JobService(storage, repository, command_publisher=publisher)
    service.enrich_job_file_urls = AsyncMock()

    with pytest.raises(ValueError, match="does not match this submission"):
        await service.get_direct_submission(source_url, owner)

    repository.get_by_id.assert_awaited_once_with(job_id)
    publisher.publish.assert_not_awaited()
