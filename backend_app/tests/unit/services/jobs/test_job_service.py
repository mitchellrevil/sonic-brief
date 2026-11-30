import pytest
from unittest.mock import MagicMock, AsyncMock
from app.services.jobs.job_service import JobService, invalidate_job_cache, rewrite_transcription_speaker_names, _job_cache
from app.services.jobs.job_route_workflow_service import _jobs_cache
from app.repositories.jobs import JobRepository
from app.services.storage.blob_service import StorageService
from app.core.config import AppConfig


@pytest.mark.asyncio
async def test_page_enrichment_reads_each_template_once_without_cross_request_staleness(job_service):
    prompt_store = MagicMock()
    prompt_store.get_template_inference_settings = AsyncMock(
        return_value={"analysis_model": "first", "provider_parameters": {"temperature": 1}}
    )
    job_service.prompt_store = prompt_store
    jobs = [{"id": str(i), "prompt_subcategory_id": "shared-template",
             "file_path": f"http://blob/{i}.wav"} for i in range(12)]
    result = await job_service.enrich_jobs_file_urls(jobs)
    prompt_store.get_template_inference_settings.assert_awaited_once_with("shared-template")
    assert [job["id"] for job in result] == [str(i) for i in range(12)]
    assert all(job["file_path"].endswith("?sas") for job in result)
    result[0]["prompt_inference_settings"]["provider_parameters"]["temperature"] = 0
    assert result[1]["prompt_inference_settings"]["provider_parameters"]["temperature"] == 1

    prompt_store.get_template_inference_settings.return_value = {"analysis_model": "updated"}
    updated = await job_service.enrich_jobs_file_urls([{"prompt_subcategory_id": "shared-template"}])
    assert updated[0]["prompt_inference_settings"]["analysis_model"] == "updated"
    assert prompt_store.get_template_inference_settings.await_count == 2


@pytest.mark.asyncio
async def test_page_enrichment_preserves_missing_and_failed_template_behavior(job_service):
    prompt_store = MagicMock()
    async def get_settings(template_id):
        if template_id == "failed":
            raise RuntimeError("Unavailable")
        return None
    prompt_store.get_template_inference_settings = AsyncMock(side_effect=get_settings)
    job_service.prompt_store = prompt_store
    jobs = [{"prompt_subcategory_id": template} for template in ("failed", "failed", "missing")]
    result = await job_service.enrich_jobs_file_urls(jobs)
    assert all("prompt_inference_settings" not in job for job in result)
    assert prompt_store.get_template_inference_settings.await_count == 2

@pytest.fixture
def mock_storage():
    storage = MagicMock(spec=StorageService)
    storage.add_sas_token_to_url = AsyncMock(side_effect=lambda url: f"{url}?sas" if url else None)
    storage.download_text_from_blob = AsyncMock()
    storage.upload_text_to_blob = AsyncMock()
    return storage

@pytest.fixture
def mock_job_repository():
    repository = MagicMock(spec=JobRepository)
    repository.get_by_id = AsyncMock()
    repository.query = AsyncMock()
    repository.create = AsyncMock()
    repository.replace = AsyncMock()
    return repository

@pytest.fixture
def mock_config():
    config = MagicMock(spec=AppConfig)
    config.azure_storage_account_url = "https://test.blob.core.windows.net"
    config.azure_storage_key = "test-key"
    config.azure_storage_recordings_container = "recordings"
    return config

@pytest.fixture
def job_service(mock_storage, mock_job_repository):
    return JobService(mock_storage, mock_job_repository, command_publisher=AsyncMock())


@pytest.fixture(autouse=True)
async def clear_job_caches():
    await _job_cache.clear()
    await _jobs_cache.clear()
    yield
    await _job_cache.clear()
    await _jobs_cache.clear()


@pytest.mark.asyncio
async def test_teams_summaries_are_owner_scoped_and_do_not_read_or_sign_job_content(job_service, mock_job_repository, mock_storage):
    mock_job_repository.query.return_value = [{"id": "job-1", "teams_event_id": "event-1", "status": "completed"}]
    result = await job_service.get_teams_import_summaries({"id": "owner-1"})
    query, params = mock_job_repository.query.call_args.args
    assert "c.user_id = @user_id" in query
    assert "c.deleted = false" in query
    assert {"name": "@user_id", "value": "owner-1"} in params
    assert "file_path" not in query
    assert result[0]["teams_event_id"] == "event-1"
    mock_storage.add_sas_token_to_url.assert_not_called()
    mock_storage.download_text_from_blob.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("status_filter", "statuses"), [
    ("processing", ["processing", "pending", "transcribing", "transcribed", "analysing"]),
    ("failed", ["failed", "error"]),
])
async def test_list_status_groups_apply_to_both_jobs_and_count(job_service, mock_job_repository, status_filter, statuses):
    mock_job_repository.query.side_effect = [[], [0]]
    result = await job_service.get_jobs_with_filters(current_user={"id": "owner-1"}, status=status_filter)
    assert result == {"jobs": [], "count": 0}
    for call in mock_job_repository.query.call_args_list:
        query, params = call.args
        assert "c.status IN (" in query
        assert [param["value"] for param in params if param["name"].startswith("@status_")] == statuses
        assert {"name": "@user_id", "value": "owner-1"} in params


def test_job_serialization_retains_teams_source_and_transcript_revision():
    from app.models.job import Job

    source = {"kind": "teams", "event_id": "calendar-event-1"}
    job = Job.from_dict({
        "id": "job-1", "user_id": "owner-1", "displayname": "Review", "file_name": "review.vtt", "file_path": "https://storage/review.vtt",
        "source": source, "teams_event_id": "calendar-event-1", "transcription_revision": "2026-09-10T10:00:00Z",
        "speaker_identification": {"applied": False, "reason": "no_speaker_headers"},
    })
    saved = job.to_dict()
    assert saved["source"] == source
    assert saved["transcription_revision"] == "2026-09-10T10:00:00Z"
    assert saved["speaker_identification"]["reason"] == "no_speaker_headers"

@pytest.mark.asyncio
class TestJobServiceGet:
    async def test_get_job_cache_miss(self, job_service, mock_job_repository):
        job_id = "job-1"
        job_doc = {"id": job_id, "type": "job"}
        mock_job_repository.get_by_id.return_value = job_doc
        
        # Clear cache
        await _job_cache.clear()
        
        result = await job_service.get_job(job_id)
        assert result == job_doc
        mock_job_repository.get_by_id.assert_called_with(job_id)

    async def test_get_job_cache_hit(self, job_service, mock_job_repository):
        job_id = "job-1"
        job_doc = {"id": job_id, "type": "job"}
        
        # Pre-populate cache
        await _job_cache.set(f"job:{job_id}", job_doc)
        
        result = await job_service.get_job(job_id)
        assert result == job_doc
        mock_job_repository.get_by_id.assert_not_called()

    async def test_get_job_error(self, job_service, mock_job_repository):
        job_id = "job-1"
        mock_job_repository.get_by_id.side_effect = RuntimeError("DB Error")
        await _job_cache.clear()
        
        result = await job_service.get_job(job_id)
        assert result is None

@pytest.mark.asyncio
class TestJobServiceFilters:
    async def test_get_jobs_with_filters(self, job_service, mock_job_repository):
        current_user = {"id": "user-1", "permission": "user"}
        
        # Mock query_jobs to return jobs and count
        jobs = [{"id": "job-1", "user_id": "user-1", "file_path": "http://blob/file.wav", "expires_at": "2026-10-25T07:28:03Z"}]
        count = [10]
        
        mock_job_repository.query.side_effect = [jobs, count]
        
        result = await job_service.get_jobs_with_filters(
            current_user=current_user,
            limit=5,
            offset=0
        )
        
        assert result["count"] == 10
        assert len(result["jobs"]) == 1
        job = result["jobs"][0]
        assert job["expires_at"] == "2026-10-25T07:28:03Z"
        assert job["is_owned"] is True
        assert job["user_permission"] == "user"
        assert job["file_path"] == "http://blob/file.wav?sas" # Enriched

        data_query = mock_job_repository.query.call_args_list[0].args[0]
        assert "c.audio_duration_seconds" in data_query
        assert "c.audio_duration_minutes" in data_query
        assert "c._ts" in data_query
        assert "c.ttl" in data_query
        assert "c.expires_at" in data_query

    async def test_get_jobs_with_filters_empty(self, job_service, mock_job_repository):
        current_user = {"id": "user-1"}
        mock_job_repository.query.side_effect = [[], []]
        
        result = await job_service.get_jobs_with_filters(current_user=current_user)
        assert result["count"] == 0
        assert result["jobs"] == []

    async def test_compose_query_where_params(self, job_service):
        # Test basic
        sql, params = job_service._compose_query_where_params("user-1", None, None)
        assert "c.user_id = @user_id" in sql
        assert any(p["name"] == "@user_id" and p["value"] == "user-1" for p in params)
        
        # Test with job_id and status
        sql, params = job_service._compose_query_where_params("user-1", "job-1", status="completed")
        assert "c.id = @job_id" in sql
        assert "c.status = @status" in sql
        assert any(p["name"] == "@job_id" and p["value"] == "job-1" for p in params)
        assert any(p["name"] == "@status" and p["value"] == "completed" for p in params)

        # A match on page two remains a database query: search is applied before OFFSET/LIMIT.
        sql, params = job_service._compose_query_where_params(
            "user-1", None, search="page two match"
        )
        assert "CONTAINS(c.displayname, @search, true)" in sql
        assert {"name": "@search", "value": "page two match"} in params

        # Test with created_at range
        start_iso = "2025-01-01T00:00:00+00:00"
        end_iso = "2025-01-01T23:59:59.999000+00:00"
        sql, params = job_service._compose_query_where_params("user-1", None, None, created_at_start=start_iso, created_at_end=end_iso)
        assert "created_at >= @created_at_start" in sql
        assert "created_at <= @created_at_end" in sql
        assert any(p["name"] == "@created_at_start" and p["value"] == start_iso for p in params)
        assert any(p["name"] == "@created_at_end" and p["value"] == end_iso for p in params)

    async def test_compose_query_where_params_no_user(self, job_service):
        with pytest.raises(ValueError):
            job_service._compose_query_where_params(None, None, None)

@pytest.mark.asyncio
class TestEnrichment:
    async def test_enrich_job_file_urls(self, job_service):
        job = {
            "file_path": "http://blob/file.wav",
            "transcription_file_path": "http://blob/trans.txt",
            "analysis_file_path": "http://blob/analysis.txt",
            "file_name": "file.wav"
        }
        
        enriched = await job_service.enrich_job_file_urls(job)
        
        assert enriched["file_path"] == "http://blob/file.wav?sas"
        assert enriched["transcription_file_path"] == "http://blob/trans.txt?sas"
        assert enriched["analysis_file_path"] == "http://blob/analysis.txt?sas"
        assert enriched["displayname"] == "file.wav"

    async def test_enrich_job_file_urls_defaults(self, job_service):
        job = {"file_path": "http://blob/file.wav"}
        enriched = await job_service.enrich_job_file_urls(job)
        assert enriched["file_name"] == "file.wav"
        assert enriched["displayname"] == "file.wav"


@pytest.mark.asyncio
class TestTranscriptionSpeakerNames:
    async def test_rewrite_transcription_speaker_names_preserves_old_format_and_named_headers(self):
        text = (
            "--- Speaker 1 @ 00:00:00.120 ---\n"
            "  [00:00:00.120] Hello\n"
            "--- Speaker 2: Bob @ 00:00:05.000 ---\n"
            "  [00:00:05.000] Hi\n"
        )

        result = rewrite_transcription_speaker_names(text, {"1": "Jane Smith", "2": ""})

        assert "--- Speaker 1: Jane Smith @ 00:00:00.120 ---" in result
        assert "--- Speaker 2 @ 00:00:05.000 ---" in result
        assert "[00:00:05.000] Hi" in result

    async def test_update_transcription_speaker_names_rewrites_blob_and_text_content(
        self,
        job_service,
        mock_storage,
        mock_job_repository,
    ):
        job = {
            "id": "job-1",
            "type": "job",
            "text_content": "--- Speaker 1 @ 00:00:00.120 ---\n  [00:00:00.120] Hello\n",
            "transcription_file_path": "https://storage.blob.core.windows.net/uploads/transcription.txt",
        }
        mock_storage.upload_text_to_blob.return_value = job["transcription_file_path"]
        mock_job_repository.replace.side_effect = lambda job_id, doc: doc

        updated = await job_service.update_transcription_speaker_names(job, {"1": "Jane Smith"})

        assert "--- Speaker 1: Jane Smith @ 00:00:00.120 ---" in updated
        mock_storage.upload_text_to_blob.assert_awaited_once_with(job["transcription_file_path"], updated)
        mock_job_repository.replace.assert_awaited_once()
        replaced_job = mock_job_repository.replace.call_args.args[1]
        assert replaced_job["text_content"] == updated

    async def test_single_recording_speaker_edits_reach_the_saved_evidence(
        self, job_service, mock_storage, mock_job_repository
    ):
        text = "--- Speaker 1 @ 00:00:00.120 ---\n  Hello\n"
        job = {"id": "recording", "documents": [{"id": "recording"}],
               "transcription_file_path": "transcript", "analysis_evidence_path": "evidence"}
        mock_storage.download_text_from_blob.side_effect = [text, f"[D1] call.wav\n{text}"]
        await job_service.update_transcription_speaker_names(job, {"1": "Jane"})
        updates = dict(call.args for call in mock_storage.upload_text_to_blob.await_args_list)
        assert updates["evidence"] == f"[D1] call.wav\n{updates['transcript']}"
        assert "Speaker 1: Jane" in updates["transcript"]

@pytest.mark.asyncio
class TestUploadAndCreate:
    async def test_upload_and_create_job(self, job_service, mock_storage, mock_job_repository):
        mock_storage.upload_file = AsyncMock(return_value="http://blob/original.wav")
        mock_job_repository.create.side_effect = lambda doc: doc
        
        owner = {"id": "user-1", "email": "test@example.com"}
        metadata = {"custom": "data"}
        
        result = await job_service.upload_and_create_job(
            "local/path.wav", "original.wav", owner, metadata
        )
        
        assert result["file_path"] == "http://blob/original.wav?sas" # Enriched
        assert result["user_id"] == "user-1"
        assert result["file_name"] == "original.wav"
        assert result["custom"] == "data"
        assert result["status"] == "queued"
        
        mock_storage.upload_file.assert_called_with("local/path.wav", "original.wav")
        mock_job_repository.create.assert_called()

    async def test_upload_and_create_job_invalidates_cached_job_lists(self, job_service, mock_storage, mock_job_repository):
        mock_storage.upload_file = AsyncMock(return_value="http://blob/original.wav")
        mock_job_repository.create.side_effect = lambda doc: doc
        await _jobs_cache.set("jobs:service:user-1:none:none:none:none:12:0", {"status": 200, "jobs": []})

        await job_service.upload_and_create_job(
            "local/path.wav",
            "original.wav",
            {"id": "user-1", "email": "test@example.com"},
        )

        assert await _jobs_cache.get("jobs:service:user-1:none:none:none:none:12:0") is None

    async def test_upload_and_create_job_error(self, job_service, mock_storage, mock_job_repository):
        mock_storage.upload_file = AsyncMock(return_value="http://blob/uploaded.wav")
        mock_job_repository.create.side_effect = RuntimeError("DB Error")
        
        with pytest.raises(Exception):
            await job_service.upload_and_create_job(
                "local/path.wav", "original.wav", {"id": "u1"}
            )

@pytest.mark.asyncio
class TestCreateJobFromBlob:
    async def test_create_job_from_blob_does_not_update_blob_after_upload(self, job_service, mock_storage, mock_job_repository):
        blob_url = "https://storage.blob.core.windows.net/uploads/recording.wav"
        owner = {"id": "user-1", "email": "test@example.com"}
        
        # Mock verify_blob_exists to return a size
        mock_storage.verify_blob_exists = AsyncMock(return_value=1024)
        
        # Create a job doc to return from cosmos.create_job
        job_doc = {
            "id": "job-abc123",
            "type": "job",
            "created_at": "2025-01-01T00:00:00+00:00",
            "user_id": "user-1",
            "user_email": "test@example.com",
            "file_name": "recording.wav",
            "file_path": blob_url,
            "file_size_bytes": 1024,
            "status": "uploaded",
            "upload_method": "direct",
        }
        mock_job_repository.create.return_value = job_doc
        
        mock_storage.set_blob_metadata = AsyncMock()
        
        result = await job_service.create_job_from_blob(blob_url, "recording.wav", owner)
        
        mock_job_repository.create.assert_called_once()
        mock_storage.set_blob_metadata.assert_not_called()
        assert result["id"] == "job-abc123"

    async def test_create_job_from_blob_returns_created_job(self, job_service, mock_storage, mock_job_repository):
        blob_url = "https://storage.blob.core.windows.net/uploads/recording.wav"
        owner = {"id": "user-1", "email": "test@example.com"}
        
        mock_storage.verify_blob_exists = AsyncMock(return_value=1024)
        
        job_doc = {
            "id": "job-abc123",
            "type": "job",
            "created_at": "2025-01-01T00:00:00+00:00",
            "user_id": "user-1",
            "user_email": "test@example.com",
            "file_name": "recording.wav",
            "file_path": blob_url,
            "file_size_bytes": 1024,
            "status": "uploaded",
            "upload_method": "direct",
        }
        mock_job_repository.create.return_value = job_doc
        
        result = await job_service.create_job_from_blob(blob_url, "recording.wav", owner)
        
        assert result["id"] == "job-abc123"
        assert result["file_path"].startswith(blob_url)

@pytest.mark.asyncio
class TestMisc:
    async def test_invalidate_job_cache(self):
        job_id = "job-1"
        await _job_cache.set(f"job:{job_id}", {})
        await _jobs_cache.set("jobs:test", {"status": 200})
        await invalidate_job_cache(job_id)
        assert await _job_cache.get(f"job:{job_id}") is None
        assert await _jobs_cache.get("jobs:test") is None

    async def test_close(self, job_service):
        # Should just log
        job_service.close()
