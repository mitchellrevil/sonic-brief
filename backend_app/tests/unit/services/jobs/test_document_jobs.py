import asyncio
import copy
import io
import json
import wave
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
import pytest
from pydantic import ValidationError as SchemaValidationError
from app.api.v1.routes.uploads import complete_direct_upload
from app.repositories.jobs import JobRepository
from app.services.jobs.job_service import JobService
from app.services.jobs.document_job_service import DocumentJobService
from app.models.failure_reason import explain_failure
from app.core.errors.domain import ApplicationError
from app.schemas.uploads import AttachmentUploadCompleteRequest, UploadAttachmentTarget, UploadCompleteRequest
from app.services.uploads.upload_workflow_service import UploadWorkflowService


class Repository:
    _parse_expiry = staticmethod(JobRepository._parse_expiry)

    def __init__(self):
        self.ensure_recovery_available = AsyncMock()
        self.saved = {}
        self.revision = 0

    async def create(self, job):
        self.revision += 1
        self.saved = copy.deepcopy(dict(job, _etag=str(self.revision)))
        return copy.deepcopy(self.saved)

    async def get_by_id(self, job_id):
        await asyncio.sleep(0)
        return copy.deepcopy(self.saved)

    async def replace_if_unchanged(self, job_id, job, expected_etag):
        await asyncio.sleep(0)
        if expected_etag != self.saved["_etag"]:
            return False
        await self.create(job)
        return True


@pytest.fixture
def service():
    jobs = JobService(AsyncMock(), Repository(), command_publisher=AsyncMock())
    jobs.storage.upload_file.return_value = "https://storage/recordings/file.txt"
    return DocumentJobService(jobs)


async def draft(service, names=("a.txt", "b.txt")):
    return await service.create(
        {"id": "owner"}, list(names), {"prompt_subcategory_id": "template"}
    )


async def confirm_source(service, job_id, document_id, filename, *, retry=False):
    @asynccontextmanager
    async def validated_file():
        yield filename, 5, {}

    return await service.complete_upload(
        job_id, document_id, {"id": "owner"}, filename,
        f"https://storage/staging/{filename}", validated_file(), retry=retry,
    )


@pytest.mark.asyncio
async def test_single_and_mixed_uploads_queue_the_same_wav_duration(service):
    job = await draft(service, ("notes.txt", "recording.wav"))
    storage = service.jobs.storage
    storage.is_expected_direct_upload_blob = MagicMock(return_value=True)
    workflow = UploadWorkflowService(
        storage_service=storage, job_service=service.jobs,
        analytics_service=AsyncMock(), prompt_catalog=AsyncMock(),
        upload_semaphore=asyncio.Semaphore(1),
    )
    audio = io.BytesIO()
    with wave.open(audio, "wb") as recording:
        recording.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        recording.writeframes(bytes(31 * 1024 * 1024))
    contents = {"notes.txt": io.BytesIO(b"Example source."), "recording.wav": audio}

    async def stream_blob(blob_url, *, etag):
        assert etag == "blob-etag"
        content = contents[blob_url.rsplit("/", 1)[-1]]
        content.seek(0)
        while chunk := content.read(1024 * 1024):
            yield chunk

    storage.stream_blob_content = stream_blob
    user = {"id": "owner"}
    for document in job["documents"]:
        name = document["file_name"]
        blob_url = f"https://example.invalid/staging/{name}"
        size = contents[name].getbuffer().nbytes
        storage.get_blob_size_and_etag.return_value = (size, "blob-etag")
        storage.upload_file.return_value = f"https://example.invalid/validated/{name}"
        target = UploadAttachmentTarget(job_id=job["id"], document_id=document["id"], filename=name)
        body = AttachmentUploadCompleteRequest(blob_url=blob_url, attachment=target)
        with pytest.raises(SchemaValidationError):
            UploadCompleteRequest.model_validate(body.model_dump())
        response = await complete_direct_upload(
            body=body, current_user=user, upload_workflow=workflow,
        )
        assert response.status_code == 201
        result = json.loads(response.body)
        saved = service.document(result, document["id"])
        assert saved["status"] == "uploaded"
        assert saved["file_size_bytes"] == size
        if name.endswith(".wav"):
            assert saved["audio_duration_minutes"] == pytest.approx(31 * 1024**2 / (2 * 16000 * 60))
        else:
            assert "audio_duration_minutes" not in saved
        assert saved["file_path"] != blob_url
        assert result["id"] == job["id"]
        assert result["document_draft"] is True
        replay = await workflow.complete_direct_upload(
            blob_url=blob_url, filename=name, current_user=user, attachment=target,
        )
        assert replay["id"] == result["id"]
        assert service.document(replay, document["id"]) == saved

    assert storage.upload_file.await_count == 2
    service.jobs.command_publisher.publish.assert_not_awaited()

    mixed = await service.start(job["id"], user)
    mixed_wav = mixed["documents"][1]
    async def store_source(path, filename, *, stable_blob_name):
        return f"https://example.invalid/validated/{stable_blob_name}"

    storage.upload_file.side_effect = store_source
    single_jobs = JobService(storage, Repository(), command_publisher=AsyncMock())
    single_workflow = UploadWorkflowService(
        storage_service=storage, job_service=single_jobs,
        analytics_service=AsyncMock(), prompt_catalog=AsyncMock(),
        upload_semaphore=asyncio.Semaphore(1),
    )
    await single_workflow.complete_direct_upload(
        blob_url="https://example.invalid/staging/recording.wav", filename="recording.wav", current_user=user,
    )
    single_wav = single_jobs.repository.saved["documents"][0]
    assert single_wav["file_size_bytes"] == mixed_wav["file_size_bytes"]
    assert single_wav["audio_duration_minutes"] == mixed_wav["audio_duration_minutes"]
    single_jobs.command_publisher.publish.assert_awaited_once()



@pytest.mark.parametrize("duration_hint", [None, 90.0])
@pytest.mark.asyncio
async def test_attachment_keeps_browser_duration_if_media_probe_cannot_measure_it(service, duration_hint):
    job = await draft(service, ("call.webm",))
    storage = service.jobs.storage
    storage.is_expected_direct_upload_blob = MagicMock(return_value=True)
    payload = b"\x1a\x45\xdf\xa3" + bytes(124)
    storage.get_blob_size_and_etag.return_value = (len(payload), "etag")

    async def stream_blob(blob_url, *, etag):
        yield payload

    storage.stream_blob_content = stream_blob
    workflow = UploadWorkflowService(
        storage_service=storage, job_service=service.jobs, analytics_service=AsyncMock(),
        prompt_catalog=AsyncMock(), upload_semaphore=asyncio.Semaphore(1),
    )
    doc = job["documents"][0]
    result = await workflow.complete_direct_upload(
        blob_url="https://example.invalid/staging/call.webm", filename="call.webm",
        current_user={"id": "owner"}, attachment=UploadAttachmentTarget(
            job_id=job["id"], document_id=doc["id"], filename="call.webm",
            audio_duration_seconds=duration_hint,
        ),
    )
    source = result["documents"][0]
    assert source["status"] == "uploaded"
    assert source.get("audio_duration_minutes") == (1.5 if duration_hint else None)


@pytest.mark.asyncio
async def test_partial_upload_requires_explicit_start_and_keeps_success(service):
    job = await draft(service)
    a, b = job["documents"]
    await confirm_source(service, job["id"], a["id"], "a.txt")
    service.jobs.storage.upload_file.side_effect = TimeoutError("connection timeout")
    result = await confirm_source(service, job["id"], b["id"], "b.txt")
    assert [d["status"] for d in result["documents"]] == ["uploaded", "upload_failed"]
    assert result["documents"][1]["failure"]["retryable"]
    service.jobs.command_publisher.publish.assert_not_awaited()
    result = await service.start(job["id"], {"id": "owner"})
    assert not result["document_draft"]
    assert result["documents"][0]["file_path"]
    service.jobs.command_publisher.publish.assert_awaited_once()


@pytest.mark.asyncio
async def test_one_upload_retry_persists_after_service_restart(service):
    job = await draft(service, ("a.txt",))
    doc = job["documents"][0]
    service.jobs.storage.upload_file.side_effect = TimeoutError("connection timeout")
    for retry in (False, True):
        result = await confirm_source(
            DocumentJobService(service.jobs), job["id"], doc["id"], "a.txt", retry=retry,
        )
    assert result["documents"][0]["upload_retry_count"] == 1
    with pytest.raises(ApplicationError):
        await confirm_source(service, job["id"], doc["id"], "a.txt", retry=True)
    await service.remove(job["id"], doc["id"], {"id": "owner"})
    assert service.repository.saved["documents"][0]["status"] == "removed"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["recording.wav", "document.pdf"])
async def test_simultaneous_manual_retries_only_one_wins(service, name):
    await service.repository.create(
        dict(
            id="job",
            type="job",
            user_id="owner",
            status="failed",
            file_path=name,
            error_message="connection timeout",
        )
    )
    results = await asyncio.gather(
        service.retry("job", {"id": "owner"}),
        service.retry("job", {"id": "owner"}),
        return_exceptions=True,
    )
    assert sum(isinstance(r, ApplicationError) for r in results) == 1
    assert service.repository.saved["manual_retry_count"] == 1
    service.jobs.command_publisher.publish.assert_awaited_once()
    service.repository.saved["status"] = "failed"
    service.repository.saved["error_message"] = "connection timeout"
    with pytest.raises(ApplicationError):
        await DocumentJobService(service.jobs).retry("job", {"id": "owner"})


@pytest.mark.asyncio
async def test_non_retryable_and_other_owner_cannot_retry(service):
    await service.repository.create(
        dict(
            id="job",
            type="job",
            user_id="owner",
            status="failed",
            file_path="x.pdf",
            error_message="encrypted PDF",
        )
    )
    for owner in ("owner", "other"):
        with pytest.raises(ApplicationError):
            await service.retry("job", {"id": owner})
    service.jobs.command_publisher.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_queue_failure_can_republish_without_second_processing_retry(service):
    from app.services.jobs.reprocess_queue import ReprocessQueueError

    await service.repository.create(
        dict(
            id="job",
            type="job",
            user_id="owner",
            status="failed",
            file_path="x.wav",
            error_message="connection timeout",
        )
    )
    service.jobs.command_publisher.publish.side_effect = [
        ReprocessQueueError("unavailable"),
        None,
    ]
    with pytest.raises(ApplicationError):
        await service.retry("job", {"id": "owner"})
    await service.start("job", {"id": "owner"})
    assert service.repository.saved["manual_retry_count"] == 1
    assert (
        service.jobs.command_publisher.publish.await_args_list[0]
        == service.jobs.command_publisher.publish.await_args_list[1]
    )


@pytest.mark.asyncio
async def test_expired_upload_is_removable_and_retriable_only_once(service):
    job = await draft(service, ("a.txt",))
    service.repository.saved["documents"][0].update(
        status="uploading",
        upload_started_at=(datetime.now(UTC) - timedelta(minutes=11)).isoformat(),
        upload_token="old",
    )
    result = await service.settle_interrupted_uploads(job["id"], {"id": "owner"})
    assert result["documents"][0]["status"] == "upload_failed"
    assert result["documents"][0]["failure"]["retryable"]
    await service.remove(job["id"], result["documents"][0]["id"], {"id": "owner"})


@pytest.mark.parametrize(
    "error,retry",
    [
        ("encrypted PDF", False),
        ("No readable text", False),
        ("Unsupported format", False),
        ("No prompts found", False),
        ("BlobNotFound", False),
        ("connection timeout", True),
        ("rate limit", True),
        ("unrecognised failure", False),
    ],
)
def test_failure_policy(error, retry):
    failure = explain_failure(error)
    assert failure["retryable"] == retry
    assert failure["next_action"]


@pytest.mark.asyncio
async def test_document_processing_retry_keeps_success_and_limit(service):
    job = await draft(service)
    first, second = service.repository.saved["documents"]
    first.update(status="processed", text_path="cached", file_path="one.txt")
    second.update(
        status="processing_failed",
        file_path="two.txt",
        failure=explain_failure("connection timeout"),
    )
    service.repository.saved.update(
        status="completed", document_draft=False, file_path="one.txt"
    )
    updated = await service.retry(job["id"], {"id": "owner"}, second["id"])
    assert updated["documents"][0]["text_path"] == "cached"
    assert updated["documents"][1]["processing_retry_count"] == 1
    assert updated["documents"][1]["status"] == "uploaded"
    service.repository.saved["status"] = "completed"
    service.repository.saved["documents"][1].update(
        status="processing_failed", failure=explain_failure("connection timeout")
    )
    with pytest.raises(ApplicationError):
        await service.retry(job["id"], {"id": "owner"}, second["id"])


@pytest.mark.asyncio
async def test_invalid_upload_gets_permanent_failure_without_losing_other_document(
    service,
):
    job = await draft(service)
    result = await confirm_source(service, job["id"], job["documents"][0]["id"], "different.txt")
    assert result["documents"][0]["status"] == "upload_failed"
    assert not result["documents"][0]["failure"]["retryable"]
    assert result["documents"][1]["status"] == "pending"


def test_failure_policy_matches_worker_package():
    from pathlib import Path

    root = Path(__file__).resolve().parents[5]
    assert (root / "backend_app/app/models/failure_reason.py").read_bytes() == (
        root / "az-func-audio/core/failure_reason.py"
    ).read_bytes()


@pytest.mark.asyncio
async def test_manifest_rejects_known_empty_and_oversized_files_before_transfer(
    service,
):
    job = await service.create(
        {"id": "owner"},
        ["empty.txt", "large.pdf", "valid.txt"],
        {},
        [0, 26 * 1024 * 1024, 20],
    )
    assert [d["status"] for d in job["documents"]] == [
        "upload_failed",
        "upload_failed",
        "pending",
    ]
    assert all(not d["failure"]["retryable"] for d in job["documents"][:2])
    service.jobs.storage.upload_file.assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_allowance_shared_across_stages_and_devices(service):
    job = await draft(service, ("a.mp3", "a.txt"))
    assert job["processing_workflow"] == "mixed_files_v1"
    file = job["documents"][0]
    assert file["status"] == "pending"
    file.update(status="processing_failed", failure=explain_failure(TimeoutError()), upload_retry_count=1)
    job.update(status="completed", document_draft=False)
    await service.repository.create(job)
    other_device = DocumentJobService(service.jobs)
    with pytest.raises(ApplicationError):
        await other_device.retry(job["id"], {"id": "owner"}, file["id"])
    assert service.repository.saved["documents"][0]["processing_retry_count"] == 0


@pytest.mark.asyncio
async def test_source_view_authorises_job_and_uses_only_the_selected_manifest_entry():
    from app.services.jobs.job_route_workflow_service import JobRouteWorkflowService

    jobs, blobs = AsyncMock(), AsyncMock()
    jobs.get_job.return_value = {"id": "job", "user_id": "owner", "documents": [
        {"id": "one", "status": "processed", "text_path": "saved-text"},
        {"id": "two", "status": "processing_failed"},
    ]}
    blobs.download_text_from_blob.return_value = "Source evidence"
    workflow = JobRouteWorkflowService(job_service=jobs, storage_service=blobs)
    assert await workflow.get_transcription_text(job_id="job", current_user={"id":"owner"}, document_id="one") == "Source evidence"
    for user, file in [("other","one"), ("owner","two"), ("owner","unknown")]:
        with pytest.raises(ApplicationError):
            await workflow.get_transcription_text(job_id="job", current_user={"id":user}, document_id=file)
    blobs.download_text_from_blob.assert_awaited_once_with("saved-text")

@pytest.mark.asyncio
async def test_uploaded_candidate_is_deleted_when_draft_is_deleted(service):
    job = await draft(service, ("one.txt",))
    async def upload(*args, **kwargs):
        service.repository.saved["deleted"] = True
        return "https://storage/recordings/candidate.txt"

    service.jobs.storage.upload_file.side_effect = upload
    with pytest.raises(ApplicationError):
        await confirm_source(service, job["id"], job["documents"][0]["id"], "one.txt")
    service.jobs.storage.delete_blob.assert_awaited_once_with("https://storage/recordings/candidate.txt")
