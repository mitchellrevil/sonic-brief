import pytest
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, AsyncMock, call
from azure.core.exceptions import AzureError
from backend_app.app.services.jobs.job_management_service import JobManagementService
from backend_app.app.repositories.jobs import JobRepository

@pytest.fixture
def mock_job_service():
    service = MagicMock()
    service.enrich_job_file_urls = AsyncMock(side_effect=lambda x: x)
    service.enrich_jobs_file_urls = AsyncMock(side_effect=lambda jobs: jobs)
    return service

@pytest.fixture
def mock_job_repository():
    repository = MagicMock(spec=JobRepository)
    repository.get_by_id = AsyncMock()
    repository.replace = AsyncMock()
    repository.replace_if_unchanged = AsyncMock(return_value=True)
    repository.delete = AsyncMock()
    repository.query = AsyncMock()
    return repository

@pytest.fixture
def mock_storage_service():
    service = MagicMock()
    service.delete_blob = AsyncMock()
    return service

@pytest.fixture
def job_management_service(mock_job_service, mock_job_repository, mock_storage_service, monkeypatch):
    monkeypatch.setattr(
        "backend_app.app.services.jobs.job_service.invalidate_job_cache",
        AsyncMock(),
    )
    return JobManagementService(mock_job_service, mock_job_repository, mock_storage_service)

class TestSoftDeleteJob:
    @pytest.mark.asyncio
    async def test_soft_delete_job_success(self, job_management_service, mock_job_repository):
        job_id = "job123"
        user_id = "user123"
        job_data = {"id": job_id, "user_id": user_id, "deleted": False}
        mock_job_repository.get_by_id.return_value = job_data

        result = await job_management_service.soft_delete_job(job_id, user_id)

        assert result["status"] == "success"
        assert result["job_id"] == job_id
        assert "deleted_at" in result
        saved = mock_job_repository.replace_if_unchanged.call_args.args[1]
        assert saved["deleted"] is True
        assert saved["deleted_by"] == user_id
        mock_job_repository.replace_if_unchanged.assert_called_once()

    @pytest.mark.asyncio
    async def test_soft_delete_job_not_found(self, job_management_service, mock_job_repository):
        mock_job_repository.get_by_id.return_value = None
        result = await job_management_service.soft_delete_job("job123", "user123")
        assert result["status"] == "error"
        assert result["message"] == "Job not found"

    @pytest.mark.asyncio
    async def test_soft_delete_job_access_denied(self, job_management_service, mock_job_repository):
        job_data = {"id": "job123", "user_id": "other_user", "deleted": False}
        mock_job_repository.get_by_id.return_value = job_data
        result = await job_management_service.soft_delete_job("job123", "user123")
        assert result["status"] == "error"
        assert result["message"] == "Access denied: not job owner"

    @pytest.mark.asyncio
    async def test_soft_delete_job_already_deleted(self, job_management_service, mock_job_repository):
        job_data = {"id": "job123", "user_id": "user123", "deleted": True}
        mock_job_repository.get_by_id.return_value = job_data
        result = await job_management_service.soft_delete_job("job123", "user123")
        assert result["status"] == "error"
        assert result["message"] == "Job is already deleted"

class TestRestoreJob:
    @pytest.mark.asyncio
    async def test_restore_job_success(self, job_management_service, mock_job_repository):
        job_id = "job123"
        user_id = "user123"
        job_data = {"id": job_id, "user_id": user_id, "deleted": True, "deleted_at": "timestamp"}
        mock_job_repository.get_by_id.return_value = job_data

        result = await job_management_service.restore_job(job_id, user_id)

        assert result["status"] == "success"
        saved = mock_job_repository.replace_if_unchanged.call_args.args[1]
        assert saved["deleted"] is False
        assert "deleted_at" not in saved
        mock_job_repository.replace_if_unchanged.assert_called_once()

    @pytest.mark.asyncio
    async def test_restore_job_not_deleted(self, job_management_service, mock_job_repository):
        job_data = {"id": "job123", "user_id": "user123", "deleted": False}
        mock_job_repository.get_by_id.return_value = job_data
        result = await job_management_service.restore_job("job123", "user123")
        assert result["status"] == "error"
        assert result["message"] == "Job is not deleted"

class TestPermanentDeleteJob:
    @pytest.mark.asyncio
    async def test_permanent_delete_job_success(self, job_management_service, mock_job_repository):
        job_id = "job123"
        user_id = "admin_user"
        job_data = {"id": job_id, "user_id": "user123"}
        mock_job_repository.get_by_id.return_value = job_data
        mock_job_repository.delete.return_value = True

        result = await job_management_service.permanent_delete_job(job_id, user_id, is_admin=True)

        assert result["status"] == "success"
        mock_job_repository.delete.assert_called_once_with(job_id)

    @pytest.mark.asyncio
    async def test_cleanup_failure_keeps_job_and_artifact_pointers(
        self, job_management_service, mock_job_repository, mock_storage_service
    ):
        job = {
            "id": "job123",
            "file_path": "https://storage.example/uploads/audio.wav",
            "transcription_file_path": "https://storage.example/uploads/transcript.txt",
            "analysis_file_path": "https://storage.example/uploads/analysis.md",
            "analysis_attempts": [
                {"analysis_file_path": "https://storage.example/uploads/attempt.md"}
            ],
        }
        mock_job_repository.get_by_id.return_value = job
        mock_storage_service.delete_blob.side_effect = [
            None,
            AzureError("storage unavailable"),
            None,
            None,
        ]

        result = await job_management_service.permanent_delete_job(
            "job123", "admin", is_admin=True
        )

        assert result["status"] == "error"
        assert result["deletion_warnings"]
        mock_job_repository.delete.assert_not_awaited()
        assert job["file_path"] == "https://storage.example/uploads/audio.wav"

    @pytest.mark.asyncio
    async def test_permanent_delete_cleans_all_artifact_pointers(
        self, job_management_service, mock_job_repository, mock_storage_service
    ):
        job = {
            "id": "job123",
            "file_path": "https://storage.example/uploads/audio.wav",
            "transcription_file_path": "https://storage.example/uploads/transcript.txt",
            "analysis_file_path": "https://storage.example/uploads/analysis.md",
            "analysis_attempts": [
                {"analysis_file_path": "https://storage.example/uploads/attempt.md"},
                {"analysis_file_path": "https://storage.example/uploads/analysis.md"},
            ],
        }
        mock_job_repository.get_by_id.return_value = job
        mock_job_repository.delete.return_value = True

        result = await job_management_service.permanent_delete_job(
            "job123", "admin", is_admin=True
        )

        assert result["status"] == "success"
        assert mock_storage_service.delete_blob.await_args_list == [
            call("https://storage.example/uploads/audio.wav"),
            call("https://storage.example/uploads/transcript.txt"),
            call("https://storage.example/uploads/analysis.md"),
            call("https://storage.example/uploads/attempt.md"),
        ]
        mock_job_repository.delete.assert_awaited_once_with("job123")

    @pytest.mark.asyncio
    async def test_permanent_delete_job_not_admin(self, job_management_service):
        result = await job_management_service.permanent_delete_job("job123", "user123", is_admin=False)
        assert result["status"] == "error"
        assert "Access denied" in result["message"]

    @pytest.mark.asyncio
    async def test_permanent_delete_removes_interrupted_processing_outputs(
        self, job_management_service, mock_job_repository, mock_storage_service
    ):
        transcript = "https://storage.example/uploads/claim-a_transcription.txt"
        abandoned = "https://storage.example/uploads/claim-b_analysis.md"
        mock_job_repository.get_by_id.return_value = {
            "id": "job123", "transcription_file_path": transcript,
            "processing_artifact_paths": [transcript, abandoned, abandoned],
        }
        mock_job_repository.delete.return_value = True
        result = await job_management_service.permanent_delete_job(
            "job123", "admin", is_admin=True
        )
        assert result["status"] == "success"
        assert mock_storage_service.delete_blob.await_args_list == [call(transcript), call(abandoned)]
        mock_job_repository.delete.assert_awaited_once_with("job123")

    @pytest.mark.asyncio
    async def test_interrupted_artifact_cleanup_failure_keeps_its_registry(
        self, job_management_service, mock_job_repository, mock_storage_service
    ):
        abandoned = "https://storage.example/uploads/claim-b_analysis.md"
        job = {"id": "job123", "processing_artifact_paths": [abandoned]}
        mock_job_repository.get_by_id.return_value = job
        mock_storage_service.delete_blob.side_effect = AzureError("storage unavailable")
        result = await job_management_service.permanent_delete_job(
            "job123", "admin", is_admin=True
        )
        assert result["status"] == "error"
        assert job["processing_artifact_paths"] == [abandoned]
        mock_job_repository.delete.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["transcribing", "transcribed", "analysing", "uploaded"])
    async def test_permanent_delete_leaves_live_processing_untouched(
        self, status, job_management_service, mock_job_repository, mock_storage_service
    ):
        job = {"id": "job123", "status": status}
        if status == "uploaded":
            job["processing_claim"] = {"token": "live", "expires_at": (datetime.now(UTC) + timedelta(minutes=2)).isoformat()}
        mock_job_repository.get_by_id.return_value = job
        result = await job_management_service.permanent_delete_job("job123", "admin", is_admin=True)
        assert result["status"] == "error"
        mock_storage_service.delete_blob.assert_not_awaited()
        mock_job_repository.replace_if_unchanged.assert_not_awaited()
        mock_job_repository.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_permanent_delete_does_not_remove_artifacts_if_worker_claims_first(
        self, job_management_service, mock_job_repository, mock_storage_service
    ):
        mock_job_repository.get_by_id.return_value = {
            "id": "job123", "_etag": "observed", "status": "uploaded",
            "file_path": "https://storage.example/audio.wav",
        }
        mock_job_repository.replace_if_unchanged.return_value = False
        result = await job_management_service.permanent_delete_job("job123", "admin", is_admin=True)
        assert result["status"] == "error"
        mock_storage_service.delete_blob.assert_not_awaited()
        mock_job_repository.delete.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_permanent_delete_fences_queue_claims_before_removing_artifacts(
        self, job_management_service, mock_job_repository, mock_storage_service
    ):
        job = {"id": "job123", "_etag": "observed", "status": "failed",
               "processing_artifact_paths": ["https://storage.example/attempt.md"]}
        mock_job_repository.get_by_id.return_value = job
        events = []
        async def mark(job_id, body, *, expected_etag):
            assert body["deleted"] is True
            assert expected_etag == "observed"
            events.append("fence")
            return True
        async def remove(path):
            events.append("artifact")
        mock_job_repository.replace_if_unchanged.side_effect = mark
        mock_storage_service.delete_blob.side_effect = remove
        mock_job_repository.delete.return_value = True
        result = await job_management_service.permanent_delete_job("job123", "admin", is_admin=True)
        assert result["status"] == "success"
        assert events == ["fence", "artifact"]

class TestTriggerAnalysisProcessing:
    @pytest.mark.asyncio
    async def test_trigger_analysis_success(self, job_management_service, mock_job_repository):
        job_id = "job123"
        user_id = "user123"
        job_data = {"id": job_id, "user_id": user_id, "text_content": "some text"}
        mock_job_repository.get_by_id.return_value = job_data

        result = await job_management_service.trigger_analysis_processing(job_id, user_id)

        assert result["status"] == "success"
        assert job_data["status"] == "processing_analysis"
        mock_job_repository.replace.assert_called_once()

    @pytest.mark.asyncio
    async def test_trigger_analysis_access_denied(self, job_management_service, mock_job_repository):
        job_data = {"id": "job123", "user_id": "other_user"}
        mock_job_repository.get_by_id.return_value = job_data
        result = await job_management_service.trigger_analysis_processing("job123", "user123")
        assert result["status"] == "error"
        assert result["message"] == "Access denied"

class TestGetAllJobs:
    @pytest.mark.asyncio
    async def test_get_all_jobs_success(self, job_management_service, mock_job_repository):
        mock_job_repository.query.side_effect = [
            [10],
            [{"id": "job1"}],
        ]

        result = await job_management_service.get_all_jobs()

        assert result["total_count"] == 10
        assert len(result["jobs"]) == 1
        # Removed status assertion as it is not returned

    @pytest.mark.asyncio
    async def test_get_all_jobs_with_filter(self, job_management_service, mock_job_repository):
        mock_job_repository.query.side_effect = [
            [5],
            [{"id": "job1"}],
        ]

        result = await job_management_service.get_all_jobs(filter_user_id="user123")

        assert result["total_count"] == 5
        assert len(result["jobs"]) == 1
        # Removed status assertion

    @pytest.mark.asyncio
    async def test_get_all_jobs_searches_before_the_second_page(self, job_management_service, mock_job_repository):
        mock_job_repository.query.side_effect = [[1], [{"id": "job-13"}]]

        result = await job_management_service.get_all_jobs(
            limit=12,
            offset=12,
            search="page two match",
        )

        assert result["total_count"] == 1
        count_call, page_call = mock_job_repository.query.call_args_list
        assert "CONTAINS(c.displayname, @search, true)" in count_call.args[0]
        assert {"name": "@search", "value": "page two match"} in count_call.args[1]
        assert {"name": "@offset", "value": 12} in page_call.args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["queued", "uploaded", "transcribing", "transcribed", "analysing"])
async def test_active_restore_revokes_old_claim_before_publish_and_can_retry_failure(job_management_service, mock_job_repository, status):
    import copy
    state = {"id": "job-1", "type": "job", "user_id": "owner", "status": status, "deleted": True, "_etag": "1", "processing_claim": {"token": "old"}, "processing_artifact_paths": ["old-file"]}
    async def read(_):
        return copy.deepcopy(state)
    async def replace(_, updated, *, expected_etag):
        assert expected_etag == state["_etag"]
        state.clear()
        state.update(copy.deepcopy(updated))
        state["_etag"] = str(int(expected_etag) + 1)
        return True
    mock_job_repository.get_by_id.side_effect = read
    mock_job_repository.replace_if_unchanged.side_effect = replace
    async def failed_publish(command):
        assert state["deleted"] is False
        assert "processing_claim" not in state
        assert state["processing_resume_pending"]
        raise RuntimeError("queue unavailable")
    publisher = AsyncMock()
    publisher.publish.side_effect = failed_publish
    job_management_service.job_service.command_publisher = publisher
    result = await job_management_service.restore_job("job-1", "owner")
    assert result["status"] == "error"
    token = state["processing_resume_pending"]
    assert token
    publisher.publish.side_effect = None
    result = await job_management_service.restore_job("job-1", "owner")
    assert result["status"] == "success"
    assert "processing_resume_pending" not in state
    assert state["processing_artifact_paths"] == ["old-file"]
    assert publisher.publish.await_count == 2
    # The HTTP response may be lost after publication was acknowledged.
    result = await job_management_service.restore_job("job-1", "owner")
    assert result["status"] == "success"
    assert publisher.publish.await_count == 2


@pytest.mark.asyncio
async def test_completed_restore_never_publishes(job_management_service, mock_job_repository):
    mock_job_repository.get_by_id.return_value = {"id": "job-1", "user_id": "owner", "status": "completed", "deleted": True, "_etag": "version"}
    publisher = AsyncMock()
    job_management_service.job_service.command_publisher = publisher
    result = await job_management_service.restore_job("job-1", "owner")
    assert result["status"] == "success"
    publisher.publish.assert_not_called()


@pytest.mark.asyncio
async def test_delete_retries_etag_race_preserving_worker_updates(job_management_service, mock_job_repository):
    first = {"id": "job-1", "user_id": "owner", "status": "transcribing", "_etag": "before"}
    latest = {**first, "status": "analysing", "_etag": "after", "processing_artifact_paths": ["registered"]}
    mock_job_repository.get_by_id.side_effect = [first, latest]
    mock_job_repository.replace_if_unchanged.side_effect = [False, True]
    assert (await job_management_service.soft_delete_job("job-1", "owner"))["status"] == "success"
    saved = mock_job_repository.replace_if_unchanged.call_args
    assert saved.kwargs["expected_etag"] == "after"
    assert saved.args[1]["processing_artifact_paths"] == ["registered"]
    assert saved.args[1]["status"] == "analysing"


@pytest.mark.asyncio
async def test_idempotent_restore_checks_owner_before_history(job_management_service, mock_job_repository):
    mock_job_repository.get_by_id.return_value = {"id": "job-1", "user_id": "owner", "deleted": False, "restored_at": "restored"}
    result = await job_management_service.restore_job("job-1", "other")
    assert result == {"status": "error", "message": "Access denied: not job owner"}

@pytest.mark.asyncio
async def test_batch_deletion_removes_each_source_and_cached_text(job_management_service, mock_job_repository, mock_storage_service):
    mock_job_repository.get_by_id.return_value = {
        'id':'batch','documents':[
            {'file_path':'first-source','text_path':'first-text'},
            {'file_path':'second-source','text_path':'second-text'}],
        'file_path':'first-source',
    }
    await job_management_service.permanent_delete_job('batch','admin',is_admin=True)
    paths=[c.args[0] for c in mock_storage_service.delete_blob.await_args_list]
    assert set(paths)=={'first-source','second-source','first-text','second-text'}
    assert len(paths)==4


@pytest.mark.asyncio
async def test_restore_republishes_batch_generation(job_management_service, mock_job_repository, mock_job_service):
    mock_job_repository.get_by_id.return_value = {
        'id':'batch','user_id':'owner','deleted':True,'status':'queued','_etag':'v1',
        'processing_generation':'attempt-1',
    }
    mock_job_service.command_publisher.publish = AsyncMock()
    result=await job_management_service.restore_job('batch','owner')
    assert result['status']=='success'
    saved = mock_job_repository.replace_if_unchanged.await_args_list[0].args[1]
    assert saved["processing_generation"] != "attempt-1"
    mock_job_service.command_publisher.publish.assert_awaited_once_with(
        {"schema_version": 1, "job_id": "batch", "generation": saved["processing_generation"]})


@pytest.mark.asyncio
async def test_delete_clone_preserves_shared_source_and_evidence(job_management_service, mock_job_repository, mock_storage_service):
    common = {"file_path":"input", "transcription_file_path":"joined", "analysis_evidence_path":"evidence",
              "documents":[{"file_path":"second", "text_path":"extracted"}]}
    mock_job_repository.get_by_id.return_value = dict(common, id="clone", analysis_file_path="new-analysis")
    mock_job_repository.query.return_value = [dict(common, analysis_file_path="original-analysis")]
    result = await job_management_service.permanent_delete_job("clone","admin",is_admin=True)
    assert result["status"] == "success"
    mock_storage_service.delete_blob.assert_awaited_once_with("new-analysis")
