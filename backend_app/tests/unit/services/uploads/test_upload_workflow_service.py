import asyncio
import os
import wave
import copy
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock

import pytest
from azure.cosmos.exceptions import CosmosResourceExistsError
from azure.core.exceptions import ResourceModifiedError
from starlette.datastructures import UploadFile

from app.core.errors.domain import ApplicationError, ValidationError
from app.services.jobs.job_service import JobService
from app.services.jobs.reprocess_queue import ReprocessQueueError
from app.services.uploads.upload_workflow_service import MAX_FILE_SIZE_BYTES, UploadWorkflowService, validate_prompt_template_usage


@pytest.mark.asyncio
@pytest.mark.parametrize("multipart", [False, True])
async def test_template_usage_validates_only_marked_session_answers(multipart):
    import json

    catalog = AsyncMock()
    catalog.require_runtime_template.return_value = {"pre_session_talking_points": [{"fields": [
        {"name": "attendees", "type": "text", "transcription_hint": True},
        {"name": "notes", "type": "text"},
    ]}]}
    data = {"attendees": "Jane Smith", "notes": "x" * 500}
    await validate_prompt_template_usage(prompt_catalog=catalog, current_user={"id": "editor"},
        prompt_subcategory_id="template", pre_session_form_data=json.dumps(data) if multipart else data)
    data["attendees"] = "x" * 101
    with pytest.raises(ValidationError):
        await validate_prompt_template_usage(prompt_catalog=catalog, current_user={"id": "editor"},
            prompt_subcategory_id="template", pre_session_form_data=json.dumps(data) if multipart else data)


def _upload(filename: str = "recording.wav", content: bytes = b"RIFF" + b"\x00" * 128) -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(content))


async def _blob_chunks(*chunks: bytes):
    for chunk in chunks:
        yield chunk


def _untagged_wav_content() -> bytes:
    content = BytesIO()
    with wave.open(content, "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(16000)
        recording.writeframes(b"\x00\x00" * 160)
    return content.getvalue()


def _service(
    *,
    storage_service=None,
    job_service=None,
    analytics_service=None,
    prompt_catalog=None,
) -> UploadWorkflowService:
    selected_job_service = job_service or AsyncMock()
    if isinstance(selected_job_service, AsyncMock):
        selected_job_service.get_direct_submission.return_value = None
        selected_job_service.has_direct_submission.return_value = False
    return UploadWorkflowService(
        storage_service=storage_service or AsyncMock(),
        job_service=selected_job_service,
        analytics_service=analytics_service or AsyncMock(),
        prompt_catalog=prompt_catalog or AsyncMock(),
        upload_semaphore=asyncio.Semaphore(1),
    )


@pytest.mark.asyncio
async def test_request_upload_token_sanitizes_filename_and_returns_sas_info():
    storage_service = AsyncMock()
    storage_service.generate_upload_sas.return_value = {
        "sas_url": "https://storage/upload.wav?sas",
        "blob_url": "https://storage/upload.wav",
        "blob_name": "2026-01-01/upload.wav",
        "container": "recordings",
        "expiry": "2026-01-01T01:00:00Z",
    }
    service = _service(storage_service=storage_service)

    result = await service.request_upload_token(
        filename="../upload.wav",
        file_size=10,
        current_user={"id": "user-123"},
    )

    storage_service.generate_upload_sas.assert_awaited_once_with("upload.wav", "user-123")
    assert result["filename"] == "upload.wav"
    assert result["sas_url"].endswith("?sas")


@pytest.mark.asyncio
async def test_complete_direct_upload_creates_job_and_tracks_analytics():
    storage_service = AsyncMock()
    storage_service.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage_service.get_blob_size_and_etag.return_value = (132, "etag-1")
    storage_service.stream_blob_content = MagicMock(
        return_value=_blob_chunks(b"RIFF", b"\x00" * 128)
    )
    job_service = AsyncMock()
    job_service.upload_and_create_direct_submission.return_value = {
        "id": "job-123",
        "status": "uploaded",
        "audio_duration_seconds": 120.0,
        "audio_duration_minutes": 2.0,
        "file_size_bytes": 132,
    }
    analytics_service = AsyncMock()
    service = _service(
        storage_service=storage_service,
        job_service=job_service,
        analytics_service=analytics_service,
    )

    result = await service.complete_direct_upload(
        blob_url="https://storage/recordings/file.wav",
        filename="file.wav",
        teams_event_id="calendar-event-1",
        current_user={"id": "user-123"},
        prompt_category_id="cat-1",
        prompt_subcategory_id=None,
        pre_session_form_data={"field": "value", "attendees": "Jane Smith, EHCP"},
        audio_duration_seconds=120.0,
        audio_duration_minutes=None,
        recording_settings={"source": "browser"},
        recording_consent={
            "accepted": True,
            "policy_version": "recording-disclaimer-v1",
            "accepted_at": "2026-09-10T10:00:00+00:00",
            "accepted_by_user_id": "untrusted-client-user",
        },
    )

    await asyncio.sleep(0.01)
    assert result["id"] == "job-123"
    create_kwargs = job_service.upload_and_create_direct_submission.await_args.kwargs
    assert create_kwargs["source_blob_url"] == "https://storage/recordings/file.wav"
    assert create_kwargs["metadata"]["upload_method"] == "direct"
    assert create_kwargs["metadata"]["file_size_bytes"] == 132
    assert create_kwargs["metadata"]["audio_duration_minutes"] == 2.0
    assert create_kwargs["metadata"]["pre_session_form_data"] == {
        "field": "value", "attendees": "Jane Smith, EHCP"
    }
    assert create_kwargs["metadata"]["teams_event_id"] == "calendar-event-1"
    assert create_kwargs["metadata"]["source"] == {"kind": "teams", "event_id": "calendar-event-1"}
    assert create_kwargs["metadata"]["recording_settings"] == {"source": "browser"}
    assert create_kwargs["metadata"]["recording_consent"] == {
        "accepted": True,
        "policy_version": "recording-disclaimer-v1",
        "accepted_at": "2026-09-10T10:00:00+00:00",
        "accepted_by_user_id": "user-123",
        "recorded_at": create_kwargs["metadata"]["recording_consent"]["recorded_at"],
    }
    _, analytics_kwargs = analytics_service.track_job_event.await_args
    assert analytics_kwargs["metadata"]["upload_method"] == "direct"
    assert analytics_kwargs["metadata"]["file_size_bytes"] == 132


def _direct_completion_components(*, publish_side_effect=None, upload_barrier=None):
    jobs = {}
    blobs = {}
    repository_lock = asyncio.Lock()
    storage = AsyncMock()
    storage.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage.get_blob_size_and_etag = AsyncMock(return_value=(132, "etag-1"))
    storage.stream_blob_content = MagicMock(
        side_effect=lambda *_args, **_kwargs: _blob_chunks(b"RIFF", b"\x00" * 128)
    )
    storage.add_sas_token_to_url = AsyncMock(side_effect=lambda url: f"{url}?sas")

    async def upload_file(file_path, original_filename, *, stable_blob_name=None):
        with open(file_path, "rb") as source:
            validated_bytes = source.read()
        if upload_barrier is not None:
            await upload_barrier()
        blob_url = f"https://account.blob.core.windows.net/recordings/{stable_blob_name}"
        blobs.setdefault(blob_url, validated_bytes)
        return blob_url

    storage.upload_file = AsyncMock(side_effect=upload_file)
    repository = MagicMock()

    async def get_by_id(job_id):
        return copy.deepcopy(jobs.get(job_id))

    async def create(job):
        async with repository_lock:
            if job["id"] in jobs:
                raise CosmosResourceExistsError(status_code=409)
            jobs[job["id"]] = copy.deepcopy(job)
            return copy.deepcopy(job)

    repository.get_by_id = AsyncMock(side_effect=get_by_id)
    repository.create = AsyncMock(side_effect=create)
    publisher = AsyncMock()
    if publish_side_effect is not None:
        publisher.publish.side_effect = publish_side_effect
    job_service = JobService(storage, repository, command_publisher=publisher)
    workflow = _service(storage_service=storage, job_service=job_service)
    return workflow, storage, repository, publisher, jobs, blobs


@pytest.mark.asyncio
async def test_direct_completion_retry_reuses_accepted_job_after_publish_failure():
    publish_count = 0

    async def publish(_command):
        nonlocal publish_count
        publish_count += 1
        if publish_count == 1:
            raise ReprocessQueueError("queue unavailable")

    workflow, storage, repository, publisher, jobs, blobs = _direct_completion_components(
        publish_side_effect=publish
    )
    args = dict(
        blob_url="https://account.blob.core.windows.net/recordings/direct/user-123/file.wav",
        filename="file.wav",
        current_user={"id": "user-123"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data=None,
        audio_duration_seconds=None,
        audio_duration_minutes=None,
        recording_settings=None,
    )

    with pytest.raises(ApplicationError) as failure:
        await workflow.complete_direct_upload(**args)
    assert failure.value.status_code == 503
    accepted = next(iter(jobs.values()))

    # The SAS source is mutable and may disappear after the server copy is saved.
    storage.get_blob_size_and_etag.side_effect = FileNotFoundError()
    retry_args = {**args, "filename": "renamed.wav"}
    retried = await workflow.complete_direct_upload(**retry_args)

    assert retried["id"] == accepted["id"]
    assert len(jobs) == 1
    assert len(blobs) == 1
    assert storage.upload_file.await_count == 1
    assert storage.get_blob_size_and_etag.await_count == 1
    assert [call.args[0] for call in publisher.publish.await_args_list] == [
        {"schema_version": 1, "job_id": accepted["id"], "generation": accepted["processing_generation"]},
    ] * 2
    assert accepted["file_path"] in blobs
    assert accepted["file_path"] != args["blob_url"]


@pytest.mark.asyncio
async def test_concurrent_direct_completions_converge_on_one_job_and_server_blob():
    reached_upload = 0
    both_uploading = asyncio.Event()

    async def upload_barrier():
        nonlocal reached_upload
        reached_upload += 1
        if reached_upload == 2:
            both_uploading.set()
        await both_uploading.wait()

    workflow, storage, repository, publisher, jobs, blobs = _direct_completion_components(
        upload_barrier=upload_barrier
    )
    workflow.upload_semaphore = asyncio.Semaphore(2)
    args = dict(
        blob_url="https://account.blob.core.windows.net/recordings/direct/user-123/file.wav",
        filename="file.wav",
        current_user={"id": "user-123"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data=None,
        audio_duration_seconds=None,
        audio_duration_minutes=None,
        recording_settings=None,
    )

    first, second = await asyncio.gather(
        workflow.complete_direct_upload(**args),
        workflow.complete_direct_upload(**args),
    )

    assert first["id"] == second["id"]
    assert len(jobs) == 1
    assert len(blobs) == 1
    assert storage.upload_file.await_count == 2
    assert repository.create.await_count == 2
    assert all(
        command.args[0]["job_id"] == first["id"]
        for command in publisher.publish.await_args_list
    )


@pytest.mark.parametrize("filename,content", [
    pytest.param("file.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 124, id="native-webm"),
    pytest.param("file.webm", _untagged_wav_content(), id="untagged-wav-webm-filename"),
    pytest.param("file.m4a", b"\x00\x00\x00\x18ftypM4A " + b"\x00" * (64 * 1024) + b"exec(", id="m4a-incidental-exec"),
])
@pytest.mark.asyncio
async def test_complete_direct_upload_accepts_supported_audio_without_conversion(filename, content):
    storage_service = AsyncMock()
    storage_service.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage_service.get_blob_size_and_etag.return_value = (len(content), "upload-etag")
    storage_service.stream_blob_content = MagicMock(
        return_value=_blob_chunks(content[:4], content[4:])
    )
    job_service = AsyncMock()
    job_service.upload_and_create_direct_submission.return_value = {"id": "webm-job", "status": "uploaded"}
    service = _service(storage_service=storage_service, job_service=job_service)

    result = await service.complete_direct_upload(
        blob_url=f"https://storage/recordings/{filename}",
        filename=filename,
        current_user={"id": "user-123"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data=None,
        audio_duration_seconds=None,
        audio_duration_minutes=None,
        recording_settings=None,
    )

    assert result["id"] == "webm-job"
    job_service.upload_and_create_direct_submission.assert_awaited_once()
    assert job_service.upload_and_create_direct_submission.await_args.kwargs["original_filename"] == filename


@pytest.mark.asyncio
async def test_multipart_upload_keeps_consent_and_derives_authenticated_actor():
    job_service = AsyncMock()
    job_service.upload_and_create_job.return_value = {"id": "job-123", "status": "uploaded"}
    service = _service(job_service=job_service)

    await service.upload_job_file(
        file=_upload(),
        current_user={"id": "authenticated-user"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data=None,
        recording_consent={
            "accepted": True,
            "policy_version": "recording-disclaimer-v1",
            "accepted_at": "2026-09-10T10:00:00+00:00",
        },
    )

    _, create_kwargs = job_service.upload_and_create_job.await_args
    consent = create_kwargs["metadata"]["recording_consent"]
    assert consent["accepted"] is True
    assert consent["accepted_by_user_id"] == "authenticated-user"
    assert consent["policy_version"] == "recording-disclaimer-v1"


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("notes.txt", b"plain transcript text"),
        ("report.pdf", b"%PDF-1.4\n" + b"\x00" * 128),
        ("report.docx", b"PK\x03\x04" + b"\x00" * 128),
    ],
)
@pytest.mark.asyncio
async def test_complete_direct_upload_accepts_supported_text_and_documents(filename, content):
    storage_service = AsyncMock()
    storage_service.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage_service.get_blob_size_and_etag.return_value = (len(content), "etag-1")
    storage_service.stream_blob_content = MagicMock(return_value=_blob_chunks(content))
    job_service = AsyncMock()
    job_service.upload_and_create_direct_submission.return_value = {
        "id": "job-123",
        "status": "uploaded",
        "file_size_bytes": len(content),
    }
    service = _service(storage_service=storage_service, job_service=job_service)

    result = await service.complete_direct_upload(
        blob_url=f"https://storage/recordings/{filename}",
        filename=filename,
        current_user={"id": "user-123"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data=None,
        audio_duration_seconds=None,
        audio_duration_minutes=None,
        recording_settings=None,
    )

    assert result["id"] == "job-123"
    create_kwargs = job_service.upload_and_create_direct_submission.await_args.kwargs
    assert create_kwargs["original_filename"] == filename


@pytest.mark.asyncio
async def test_complete_direct_upload_rejects_unbound_blob_url():
    storage_service = AsyncMock()
    storage_service.is_expected_direct_upload_blob = MagicMock(return_value=False)
    job_service = AsyncMock()
    service = _service(storage_service=storage_service, job_service=job_service)

    with pytest.raises(ApplicationError) as exc:
        await service.complete_direct_upload(
            blob_url="https://storage/recordings/other-user/file.wav",
            filename="file.wav",
            current_user={"id": "user-123"},
            prompt_category_id=None,
            prompt_subcategory_id=None,
            pre_session_form_data=None,
            audio_duration_seconds=None,
            audio_duration_minutes=None,
            recording_settings=None,
        )

    assert exc.value.status_code == 400
    job_service.get_direct_submission.assert_awaited_once()


@pytest.mark.asyncio
async def test_complete_direct_upload_rejects_oversize_blob():
    storage_service = AsyncMock()
    storage_service.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage_service.get_blob_size_and_etag.return_value = (MAX_FILE_SIZE_BYTES + 1, "etag-1")
    job_service = AsyncMock()
    service = _service(storage_service=storage_service, job_service=job_service)

    with pytest.raises(ApplicationError) as exc:
        await service.complete_direct_upload(
            blob_url="https://storage/recordings/direct/user-123/file.wav",
            filename="file.wav",
            current_user={"id": "user-123"},
            prompt_category_id=None,
            prompt_subcategory_id=None,
            pre_session_form_data=None,
            audio_duration_seconds=None,
            audio_duration_minutes=None,
            recording_settings=None,
        )

    assert exc.value.status_code == 413
    job_service.upload_and_create_direct_submission.assert_not_called()


@pytest.mark.asyncio
async def test_complete_direct_upload_caps_stream_bytes_before_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.services.uploads.upload_workflow_service.MAX_FILE_SIZE_BYTES", 4
    )
    storage_service = AsyncMock()
    storage_service.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage_service.get_blob_size_and_etag.return_value = (4, "etag-1")
    storage_service.stream_blob_content = MagicMock(
        return_value=_blob_chunks(b"1234", b"56")
    )
    service = _service(storage_service=storage_service)
    service._build_temp_upload_path = lambda filename, tmp_dir: str(tmp_path / filename)
    service._cleanup_temp_upload = MagicMock()
    service._acquire_upload_slot = AsyncMock()
    service._release_upload_slot = MagicMock()

    with pytest.raises(ApplicationError) as exc:
        await service.complete_direct_upload(
            blob_url="https://storage/recordings/direct/user-123/file.wav",
            filename="file.wav",
            current_user={"id": "user-123"},
            prompt_category_id=None,
            prompt_subcategory_id=None,
            pre_session_form_data=None,
            audio_duration_seconds=None,
            audio_duration_minutes=None,
            recording_settings=None,
        )

    assert exc.value.status_code == 413
    storage_service.stream_blob_content.assert_called_once_with(
        "https://storage/recordings/direct/user-123/file.wav", etag="etag-1"
    )
    assert os.path.getsize(tmp_path / "file.wav") == 4
    service._release_upload_slot.assert_called_once()


@pytest.mark.asyncio
async def test_complete_direct_upload_reports_etag_mismatch_as_conflict():
    storage_service = AsyncMock()
    storage_service.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage_service.get_blob_size_and_etag.return_value = (4, "etag-1")

    async def changed_blob(*args, **kwargs):
        raise ResourceModifiedError("The blob changed")
        yield b""

    storage_service.stream_blob_content = MagicMock(return_value=changed_blob())
    service = _service(storage_service=storage_service)

    with pytest.raises(ApplicationError) as exc:
        await service.complete_direct_upload(
            blob_url="https://storage/recordings/direct/user-123/file.wav",
            filename="file.wav",
            current_user={"id": "user-123"},
            prompt_category_id=None,
            prompt_subcategory_id=None,
            pre_session_form_data=None,
            audio_duration_seconds=None,
            audio_duration_minutes=None,
            recording_settings=None,
        )

    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_upload_job_file_saves_temp_file_creates_job_and_cleans_up():
    captured_path = None

    job_service = AsyncMock()

    async def upload_and_create_job(file_path, original_filename, owner_user, metadata):
        nonlocal captured_path
        captured_path = file_path
        assert os.path.exists(file_path)
        assert original_filename == "recording.wav"
        assert metadata["pre_session_form_data"] == {"field": "value"}
        return {"id": "job-123", "status": "uploaded"}

    job_service.upload_and_create_job.side_effect = upload_and_create_job
    analytics_service = AsyncMock()
    service = _service(job_service=job_service, analytics_service=analytics_service)

    result = await service.upload_job_file(
        file=_upload(),
        current_user={"id": "user-123"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data='{"field":"value"}',
    )

    await asyncio.sleep(0.01)
    assert result["id"] == "job-123"
    assert captured_path is not None
    assert not os.path.exists(captured_path)
    _, analytics_kwargs = analytics_service.track_job_event.await_args
    assert analytics_kwargs["metadata"]["upload_method"] == "multipart"
    assert analytics_kwargs["metadata"]["file_name"] == "recording.wav"


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("notes.txt", b"plain transcript text"),
        ("report.pdf", b"%PDF-1.4\n" + b"\x00" * 128),
        ("report.docx", b"PK\x03\x04" + b"\x00" * 128),
    ],
)
@pytest.mark.asyncio
async def test_upload_job_file_accepts_supported_text_and_documents(filename, content):
    job_service = AsyncMock()
    job_service.upload_and_create_job.return_value = {"id": "job-123", "status": "uploaded"}
    service = _service(job_service=job_service)

    result = await service.upload_job_file(
        file=_upload(filename=filename, content=content),
        current_user={"id": "user-123"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data=None,
    )

    assert result["id"] == "job-123"
    _, upload_args, _ = job_service.upload_and_create_job.mock_calls[0]
    assert upload_args[1] == filename


@pytest.mark.asyncio
async def test_upload_job_file_rejects_non_audio_content():
    job_service = AsyncMock()
    service = _service(job_service=job_service)

    with pytest.raises(ApplicationError) as exc:
        await service.upload_job_file(
            file=_upload(filename="recording.wav", content=b"plain text"),
            current_user={"id": "user-123"},
            prompt_category_id=None,
            prompt_subcategory_id=None,
            pre_session_form_data=None,
        )

    assert exc.value.status_code == 400
    job_service.upload_and_create_job.assert_not_called()


@pytest.mark.asyncio
async def test_upload_job_file_does_not_fail_when_analytics_runtime_error_occurs():
    job_service = AsyncMock()
    job_service.upload_and_create_job.return_value = {"id": "job-123", "status": "uploaded"}
    analytics_service = AsyncMock()
    analytics_service.track_job_event.side_effect = RuntimeError("analytics unavailable")
    service = _service(job_service=job_service, analytics_service=analytics_service)

    result = await service.upload_job_file(
        file=_upload(),
        current_user={"id": "user-123"},
        prompt_category_id=None,
        prompt_subcategory_id=None,
        pre_session_form_data=None,
    )

    assert result["id"] == "job-123"


@pytest.mark.asyncio
async def test_renewal_uses_signed_path_and_refuses_accepted_upload():
    from app.services.uploads.upload_grant import UploadGrant
    from types import SimpleNamespace
    storage = AsyncMock()
    storage.config = SimpleNamespace(jwt_secret_key="test-secret")
    storage.is_expected_direct_upload_blob = MagicMock(return_value=True)
    storage.generate_upload_sas.return_value = {"blob_url": "signed-location"}
    service = _service(storage_service=storage)
    url = "https://storage/recordings/direct/owner/2026-11-05/clip/clip.wav"
    grant = UploadGrant("test-secret").issue(owner="owner", blob_url=url, filename="clip.wav", action_id="action")
    await service.renew_upload_token(upload_grant=grant, action_id="action", current_user={"id": "owner"})
    assert storage.generate_upload_sas.await_args.kwargs["blob_name"] == "direct/owner/2026-11-05/clip/clip.wav"
    service.job_service.has_direct_submission.return_value = True
    storage.generate_upload_sas.reset_mock()
    with pytest.raises(ApplicationError) as caught:
        await service.renew_upload_token(upload_grant=grant, action_id="action", current_user={"id": "owner"})
    assert caught.value.status_code == 409
    storage.generate_upload_sas.assert_not_awaited()


@pytest.mark.asyncio
async def test_renewal_does_not_mint_for_different_authenticated_owner():
    from app.services.uploads.upload_grant import UploadGrant
    from types import SimpleNamespace
    storage = AsyncMock()
    storage.config = SimpleNamespace(jwt_secret_key="test-secret")
    service = _service(storage_service=storage)
    grant = UploadGrant("test-secret").issue(owner="owner", blob_url="https://storage/original", filename="clip.wav", action_id="action")
    with pytest.raises(ApplicationError) as caught:
        await service.renew_upload_token(upload_grant=grant, action_id="action", current_user={"id": "other"})
    assert caught.value.status_code == 403
    storage.generate_upload_sas.assert_not_awaited()


@pytest.mark.asyncio
async def test_initial_token_issues_owner_and_action_bound_grant():
    from app.services.uploads.upload_grant import UploadGrant
    from types import SimpleNamespace
    storage = AsyncMock()
    storage.config = SimpleNamespace(jwt_secret_key="test-secret")
    storage.generate_upload_sas.return_value = {
        "sas_url": "https://storage/recordings/direct/owner/clip.wav?token",
        "blob_url": "https://storage/recordings/direct/owner/clip.wav",
        "blob_name": "direct/owner/clip.wav", "container": "recordings", "expiry": "unused",
    }
    result = await _service(storage_service=storage).request_upload_token(
        filename="clip.wav", file_size=10, current_user={"id": "owner"}, action_id="action",
    )
    claim = UploadGrant("test-secret").verify(result["upload_grant"], owner="owner", action_id="action")
    assert claim["blob_url"] == result["blob_url"]
    assert claim["filename"] == "clip.wav"


@pytest.mark.asyncio
@pytest.mark.parametrize("record", [None, {"deleted": False}, {"deleted": True}])
async def test_renewal_acceptance_check_has_no_processing_side_effects(record):
    from types import SimpleNamespace
    repository = AsyncMock()
    repository.get_by_id.return_value = record
    service = SimpleNamespace(repository=repository, _direct_submission_job_id=JobService._direct_submission_job_id)
    assert await JobService.has_direct_submission(service, "https://storage/original", "owner") is (record is not None)
    repository.get_by_id.assert_awaited_once_with(JobService._direct_submission_job_id("owner", "https://storage/original"))
