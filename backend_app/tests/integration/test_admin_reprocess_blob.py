"""Tests for admin blob reset/reprocess workflow."""

from unittest.mock import AsyncMock, MagicMock
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from azure.core.exceptions import AzureError

from app.core.errors.domain import ApplicationError, ResourceNotFoundError, ValidationError
from app.repositories.jobs import JobRepository
from app.services.jobs.admin_job_reprocess_service import AdminJobReprocessService
from app.services.jobs.reprocess_queue import ReprocessQueueError


def build_service(job=None, *, download_result=b"audio", upload_result=None):
    job_repository = MagicMock(spec=JobRepository)
    job_repository.get_by_id = AsyncMock(return_value=job)
    job_repository.replace = AsyncMock()
    job_repository.replace_if_unchanged = AsyncMock(return_value=True)

    storage = AsyncMock()
    storage.download_blob_bytes = AsyncMock(return_value=download_result)
    storage.upload_blob_bytes = AsyncMock(
        return_value=upload_result or "https://storage.blob.core.windows.net/uploads/new.mp3"
    )

    publisher = AsyncMock()
    service = AdminJobReprocessService(
        storage_service=storage,
        job_repository=job_repository,
        command_publisher=publisher,
    )
    return service, job_repository, storage


def job_doc(job_id=None):
    return {
        "id": job_id or str(uuid.uuid4()),
        "_etag": '"version-1"',
        "type": "job",
        "user_id": "user-1",
        "file_name": "test.mp3",
        "file_path": "https://storage.blob.core.windows.net/uploads/test.mp3",
        "transcription_file_path": "https://storage.blob.core.windows.net/transcripts/transcript.txt",
        "analysis_file_path": "https://storage.blob.core.windows.net/analysis/analysis.docx",
        "analysis_attempts": [{"attempt": 1, "analysis_file_path": "..."}],
        "analysis_in_progress": True,
        "analysis_started_at": "2024-01-31T12:00:00Z",
        "analysis_completed_at": "2024-01-31T12:05:00Z",
        "error_message": "Previous error",
        "status": "error",
        "prompt_category_id": "cat-1",
        "prompt_subcategory_id": "subcat-1",
        "created_at": "2024-01-31T11:00:00Z",
    }


@pytest.mark.asyncio
async def test_reprocess_blob_resets_job_then_publishes_initial_processing():
    job_id = str(uuid.uuid4())
    job = job_doc(job_id)
    new_blob_url = "https://storage.blob.core.windows.net/uploads/test_new.mp3"
    service, repository, storage = build_service(job, upload_result=new_blob_url)

    result = await service.reprocess_blob(job_id, {"id": "admin-1", "permission": "Admin"})

    assert result["status"] == "success"
    assert result["job_id"] == job_id
    assert result["blob_url"] == new_blob_url
    assert "correlation_id" in result

    repository.get_by_id.assert_awaited_with(job_id)
    assert repository.get_by_id.await_count == 2
    storage.download_blob_bytes.assert_awaited_once_with("https://storage.blob.core.windows.net/uploads/test.mp3")
    storage.upload_blob_bytes.assert_awaited_once_with("test.mp3", b"audio")
    repository.replace.assert_not_awaited()
    repository.replace_if_unchanged.assert_awaited()
    service.command_publisher.publish.assert_awaited_once_with(
        {"schema_version": 1, "job_id": job_id}
    )

    updated_job = repository.replace_if_unchanged.await_args_list[0].args[1]
    assert updated_job["status"] == "queued"
    assert updated_job["file_path"] == new_blob_url
    assert updated_job["transcription_file_path"] is None
    assert updated_job["analysis_file_path"] is None
    assert updated_job["analysis_attempts"] == []
    assert updated_job["analysis_in_progress"] is False
    assert updated_job["analysis_started_at"] is None
    assert updated_job["analysis_completed_at"] is None
    assert updated_job["error_message"] is None
    assert updated_job["reset_by"] == "admin-1"
    assert updated_job["telemetry_recovery"]["queue_status"] == "queued"
    assert updated_job["prompt_category_id"] == "cat-1"
    assert updated_job["prompt_subcategory_id"] == "subcat-1"
    assert updated_job["created_at"] == "2024-01-31T11:00:00Z"


@pytest.mark.asyncio
async def test_reprocess_blob_queue_failure_retries_saved_recovery_without_copying_again(
    monkeypatch,
):
    import app.services.jobs.admin_job_reprocess_service as reprocess_module

    job = job_doc()
    service, repository, storage = build_service(job)
    published_events = []
    monkeypatch.setattr(reprocess_module, "emit_feature", lambda *a, **k: published_events.append(k))
    service.command_publisher.publish.side_effect = [
        ReprocessQueueError("queue unavailable"),
        None,
    ]

    with pytest.raises(ApplicationError) as failure:
        await service.reprocess_blob(job["id"], {"id": "admin-1"})

    assert failure.value.status_code == 503
    assert published_events == []
    first_recovery_id = job["reset_correlation_id"]
    storage.download_blob_bytes.assert_awaited_once()
    storage.upload_blob_bytes.assert_awaited_once()

    result = await service.reprocess_blob(job["id"], {"id": "admin-1"})

    assert result["correlation_id"] == first_recovery_id
    assert storage.download_blob_bytes.await_count == 1
    assert storage.upload_blob_bytes.await_count == 1
    assert service.command_publisher.publish.await_count == 2
    assert repository.replace_if_unchanged.await_count == 2
    assert len(published_events) == 1
    assert published_events[0]["milestone"] == "queued"
    assert published_events[0]["initiator"] == "administrator_recovery"


@pytest.mark.asyncio
async def test_reprocess_blob_allows_new_recovery_after_worker_start_then_failure():
    job = job_doc()
    service, _, storage = build_service(job)

    async def publish_and_start_worker(_command):
        job["status"] = "transcribing"
        job["processing_claim"] = {
            "token": "worker-1",
            "expires_at": (datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
        }

    service.command_publisher.publish.side_effect = publish_and_start_worker
    first_result = await service.reprocess_blob(job["id"], {"id": "admin-1"})
    first_correlation_id = first_result["correlation_id"]

    job["status"] = "error"
    job.pop("processing_claim")
    job["error_message"] = "Worker failed after claiming the recovery"
    service.command_publisher.publish.side_effect = None

    second_result = await service.reprocess_blob(job["id"], {"id": "admin-1"})

    assert second_result["correlation_id"] != first_correlation_id
    assert storage.download_blob_bytes.await_count == 2
    assert storage.upload_blob_bytes.await_count == 2
    assert service.command_publisher.publish.await_count == 2


@pytest.mark.asyncio
async def test_reprocess_blob_returns_success_if_queue_status_read_fails_after_publish():
    job = job_doc()
    service, repository, _ = build_service(job)
    repository.get_by_id.side_effect = [job, AzureError("Cosmos read failed")]

    result = await service.reprocess_blob(job["id"], {"id": "admin-1"})

    assert result["status"] == "success"
    service.command_publisher.publish.assert_awaited_once_with(
        {"schema_version": 1, "job_id": job["id"]}
    )


@pytest.mark.asyncio
async def test_reprocess_blob_does_not_reset_job_with_live_worker_claim():
    job = job_doc()
    job["status"] = "transcribing"
    service, repository, storage = build_service(job)

    with pytest.raises(ApplicationError) as failure:
        await service.reprocess_blob(job["id"], {"id": "admin-1"})

    assert failure.value.status_code == 409
    storage.download_blob_bytes.assert_not_awaited()
    storage.upload_blob_bytes.assert_not_awaited()
    repository.replace_if_unchanged.assert_not_awaited()
    service.command_publisher.publish.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["queued", "uploaded"])
async def test_reprocess_blob_blocks_waiting_job_with_live_worker_lease(status):
    job = job_doc()
    job["status"] = status
    job["processing_claim"] = {
        "token": "worker-1",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
    }
    service, repository, storage = build_service(job)

    with pytest.raises(ApplicationError) as failure:
        await service.reprocess_blob(job["id"], {"id": "admin-1"})

    assert failure.value.status_code == 409
    storage.download_blob_bytes.assert_not_awaited()
    repository.replace_if_unchanged.assert_not_awaited()
    service.command_publisher.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_reprocess_blob_clears_expired_worker_lease_before_reset():
    job = job_doc()
    job["processing_claim"] = {
        "token": "abandoned-worker",
        "expires_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
    }
    service, repository, _ = build_service(job)

    await service.reprocess_blob(job["id"], {"id": "admin-1"})

    reset_job = repository.replace_if_unchanged.await_args_list[0].args[1]
    assert "processing_claim" not in reset_job


@pytest.mark.asyncio
async def test_reprocess_blob_does_not_overwrite_worker_claimed_during_blob_copy():
    job = job_doc()
    service, repository, storage = build_service(job)
    repository.replace_if_unchanged.return_value = False

    with pytest.raises(ApplicationError) as failure:
        await service.reprocess_blob(job["id"], {"id": "admin-1"})

    assert failure.value.status_code == 409
    storage.download_blob_bytes.assert_awaited_once()
    storage.upload_blob_bytes.assert_awaited_once()
    repository.replace_if_unchanged.assert_awaited_once()
    service.command_publisher.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_reprocess_blob_raises_when_job_missing():
    service, _, _ = build_service(None)

    with pytest.raises(ResourceNotFoundError):
        await service.reprocess_blob("missing", {"id": "admin-1"})


@pytest.mark.asyncio
async def test_reprocess_blob_raises_when_file_path_missing():
    job = job_doc()
    job["file_path"] = None
    service, _, _ = build_service(job)

    with pytest.raises(ValidationError):
        await service.reprocess_blob(job["id"], {"id": "admin-1"})


@pytest.mark.asyncio
async def test_reprocess_blob_raises_validation_when_original_blob_missing():
    job = job_doc()
    service, _, storage = build_service(job)
    storage.download_blob_bytes.side_effect = FileNotFoundError("Blob not found")

    with pytest.raises(ValidationError):
        await service.reprocess_blob(job["id"], {"id": "admin-1"})


@pytest.mark.asyncio
async def test_reprocess_blob_route_delegates_to_service():
    from app.api.v1.routes.admin_jobs import reprocess_blob

    reprocess_service = AsyncMock()
    reprocess_service.reprocess_blob = AsyncMock(
        return_value={
            "status": "success",
            "job_id": "job-1",
            "blob_url": "https://storage/new.mp3",
            "correlation_id": str(uuid.uuid4()),
        }
    )

    result = await reprocess_blob(
        job_id="job-1",
        current_user={"id": "admin-1", "permission": "Admin"},
        reprocess_service=reprocess_service,
    )

    assert result["status"] == "success"
    reprocess_service.reprocess_blob.assert_awaited_once_with(
        "job-1",
        {"id": "admin-1", "permission": "Admin"},
    )
