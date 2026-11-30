"""
Unit tests for JobRecords.

Tests job CRUD operations, prompt management, session cleanup, and error handling.
"""

from datetime import UTC, datetime, timedelta

import pytest
from unittest.mock import Mock

from azure.core import MatchConditions
from azure.cosmos.exceptions import CosmosHttpResponseError, CosmosResourceNotFoundError
from core.errors import CosmosServiceError
from storage.job_store import JobStore


def test_cosmos_service_prefers_key_over_default_credential(monkeypatch, app_config, mock_cosmos_client):
    captured = {}
    app_config.cosmos_key = "test-cosmos-key"

    def fake_cosmos_client(*, url, credential):
        captured["url"] = url
        captured["credential"] = credential
        return mock_cosmos_client

    monkeypatch.setattr("storage.job_store.CosmosClient", fake_cosmos_client)

    JobStore(config=app_config)

    assert captured["url"] == app_config.cosmos_endpoint
    assert captured["credential"] == "test-cosmos-key"


@pytest.mark.unit
class TestCosmosServiceJobOperations:
    """Test job-related Cosmos operations."""
    
    def test_get_job_by_id_success(self, cosmos_service, sample_job_data):
        """Should retrieve job by ID."""
        # Setup
        job_id = sample_job_data["id"]
        cosmos_service.jobs_container.read_item = Mock(return_value=sample_job_data)
        
        # Execute
        result = cosmos_service.get_job_by_id(job_id)
        
        # Verify
        assert result["id"] == job_id
        assert result["status"] == "pending"
        cosmos_service.jobs_container.read_item.assert_called_once_with(
            item=job_id, partition_key=job_id
        )
    
    def test_get_job_by_id_not_found(self, cosmos_service):
        """Should return None if job not found."""
        cosmos_service.jobs_container.read_item.side_effect = RuntimeError("Not found")
        
        # Execute & Verify
        with pytest.raises(CosmosServiceError):
            cosmos_service.get_job_by_id("nonexistent-id")

    def test_get_job_by_id_returns_correct_job(self, cosmos_service, sample_job_data):
        """Should return the exact job matching the requested ID.
        
        This tests Phase 4 requirement: get_job_by_id() returns correct job.
        When there are multiple jobs, requesting a specific ID should return 
        exactly that job with all its expected fields.
        """
        # Setup - create a specific job with known fields
        job_id = "specific-job-12345"
        expected_job = {
            "id": job_id,
            "file_path": "https://storage.blob.core.windows.net/recordings/specific-file.mp3",
            "status": "processing",
            "prompt_subcategory_id": "custom-prompt",
            "user_id": "user-abc",
            "created_at": "2025-02-09T10:00:00Z",
            "original_filename": "specific-file.mp3",
        }
        
        cosmos_service.jobs_container.read_item = Mock(return_value=expected_job)
        
        # Execute
        result = cosmos_service.get_job_by_id(job_id)
        
        # Verify - check all fields match exactly
        assert result["id"] == job_id
        assert result["file_path"] == expected_job["file_path"]
        assert result["status"] == expected_job["status"]
        assert result["prompt_subcategory_id"] == expected_job["prompt_subcategory_id"]
        assert result["user_id"] == expected_job["user_id"]
        assert result["created_at"] == expected_job["created_at"]
        assert result["original_filename"] == expected_job["original_filename"]
        
        # Verify correct query was made
        cosmos_service.jobs_container.read_item.assert_called_once_with(
            item=job_id, partition_key=job_id
        )

    def test_get_job_by_id_does_not_confuse_similar_ids(self, cosmos_service):
        """Should not return a different job with a similar ID.
        
        This tests Phase 4 requirement: job lookup returns correct job.
        Even when job IDs are similar, the correct one should be returned.
        """
        # Setup - the container mock returns only when the exact ID matches
        target_job_id = "job-abc-123"
        target_job = {
            "id": target_job_id,
            "status": "completed",
            "file_path": "https://storage/recordings/target.mp3",
        }
        
        def mock_read_item(item, partition_key):
            if item == target_job_id and partition_key == target_job_id:
                return target_job
            raise RuntimeError(f"Job not found: {item}")
        
        cosmos_service.jobs_container.read_item = Mock(side_effect=mock_read_item)
        
        # Execute - request the exact job
        result = cosmos_service.get_job_by_id(target_job_id)
        
        # Verify - got the correct job
        assert result["id"] == target_job_id
        assert result["status"] == "completed"
        
        # Execute - request a similar but different ID should fail
        with pytest.raises(CosmosServiceError):
            cosmos_service.get_job_by_id("job-abc-124")  # Different last digit
    
    def test_update_job_status_success(self, cosmos_service, sample_job_data):
        """Should update job status and additional fields."""
        # Setup
        job_id = sample_job_data["id"]
        sample_job_data["_etag"] = "etag-1"
        cosmos_service.get_job_by_id = Mock(return_value=sample_job_data)
        cosmos_service.jobs_container.replace_item = Mock(return_value=sample_job_data)
        
        # Execute
        result = cosmos_service.update_job_status(
            job_id, 
            "processing",
            transcription_job_id="trans-123"
        )
        
        # Verify
        assert result["status"] == "processing"
        cosmos_service.jobs_container.replace_item.assert_called_once()
        
        # Check that updated_at was set
        replaced_item = cosmos_service.jobs_container.replace_item.call_args.kwargs.get("body")
        assert "updated_at" in replaced_item
        assert "expires_at" in replaced_item
        assert 30 * 86_400 - 2 <= replaced_item["ttl"] <= 30 * 86_400

    def test_upsert_job_preserves_existing_expiry_deadline(self, cosmos_service):
        expires_at = datetime.now(UTC) + timedelta(days=7)
        job = {
            "id": "job-1",
            "type": "job",
            "expires_at": expires_at.isoformat(),
        }

        cosmos_service.upsert_job(job)

        assert 7 * 86_400 - 2 <= job["ttl"] <= 7 * 86_400

    def test_upsert_job_sets_deadline_from_original_creation_time(self, cosmos_service):
        created_at = datetime.now(UTC) - timedelta(days=3)
        job = {
            "id": "job-1",
            "type": "job",
            "created_at": created_at.isoformat(),
        }

        cosmos_service.upsert_job(job)

        assert datetime.fromisoformat(job["expires_at"]) == created_at + timedelta(days=30)
        assert 27 * 86_400 - 2 <= job["ttl"] <= 27 * 86_400
    
    def test_update_job_status_retries_with_latest_job_after_concurrent_unshare(
        self, cosmos_service, sample_job_data
    ):
        """A concurrent share revocation survives a stale Function status write."""
        stale_job = {
            **sample_job_data,
            "_etag": "etag-before-unshare",
            "shared_with": [{"user_email": "recipient@example.com"}],
        }
        current_job = {
            **sample_job_data,
            "_etag": "etag-after-unshare",
        }
        cosmos_service.get_job_by_id = Mock(side_effect=[stale_job, current_job])
        cosmos_service.jobs_container.replace_item = Mock(
            side_effect=[
                CosmosHttpResponseError(status_code=412, message="Precondition failed"),
                current_job,
            ]
        )

        result = cosmos_service.update_job_status(
            sample_job_data["id"], "transcribing", transcription_job_id="trans-123"
        )

        assert "shared_with" not in result
        assert result["status"] == "transcribing"
        assert result["transcription_job_id"] == "trans-123"
        assert cosmos_service.get_job_by_id.call_count == 2
        assert [
            call.kwargs["etag"]
            for call in cosmos_service.jobs_container.replace_item.call_args_list
        ] == ["etag-before-unshare", "etag-after-unshare"]
        second_body = cosmos_service.jobs_container.replace_item.call_args_list[1].kwargs["body"]
        assert "shared_with" not in second_body
        assert second_body["status"] == "transcribing"
        assert second_body["transcription_job_id"] == "trans-123"

    def test_update_job_status_job_not_found(self, cosmos_service):
        """Should raise ValueError if job doesn't exist."""
        cosmos_service.get_job_by_id = Mock(return_value=None)
        
        # Execute & Verify
        with pytest.raises(CosmosServiceError, match="Job not found"):
            cosmos_service.update_job_status("missing-id", "processing")
    
    def test_update_job_with_transcription_data(self, cosmos_service, sample_job_data):
        """Should update job with transcription results."""
        # Setup
        job_id = sample_job_data["id"]
        sample_job_data["_etag"] = "etag-1"
        cosmos_service.get_job_by_id = Mock(return_value=sample_job_data)
        cosmos_service.jobs_container.replace_item = Mock(return_value=sample_job_data)
        
        transcription_text = "This is the transcribed content."
        
        # Execute
        result = cosmos_service.update_job_status(
            job_id,
            "transcribed",
            transcription_text=transcription_text,
            transcription_job_id="trans-456"
        )
        
        # Verify
        replaced_item = cosmos_service.jobs_container.replace_item.call_args.kwargs.get("body")
        assert replaced_item["transcription_text"] == transcription_text
        assert replaced_item["transcription_job_id"] == "trans-456"
    
    def test_update_job_with_analysis_data(self, cosmos_service, sample_job_data, sample_talking_points):
        """Should update job with analysis results."""
        # Setup
        job_id = sample_job_data["id"]
        sample_job_data["_etag"] = "etag-1"
        cosmos_service.get_job_by_id = Mock(return_value=sample_job_data)
        cosmos_service.jobs_container.replace_item = Mock(return_value=sample_job_data)
        
        analysis_text = "Analysis summary..."
        
        # Execute
        result = cosmos_service.update_job_status(
            job_id,
            "completed",
            analysis_text=analysis_text,
            talking_points=sample_talking_points
        )
        
        # Verify
        replaced_item = cosmos_service.jobs_container.replace_item.call_args.kwargs.get("body")
        assert replaced_item["analysis_text"] == analysis_text
        assert replaced_item["talking_points"] == sample_talking_points


@pytest.mark.unit
class TestCosmosServicePromptOperations:
    """Test prompt management operations."""
    
    def test_get_prompts_success(self, cosmos_service):
        """Should retrieve prompt text from a prompt subcategory."""
        prompt_data = {
            "id": "analysis-subcategory",
            "type": "prompt_subcategory",
            "prompts": {
                "v1": "Analyze the following content..."
            }
        }
        cosmos_service.prompts_container.query_items = Mock(return_value=[prompt_data])

        result = cosmos_service.get_prompts("analysis-subcategory")

        assert result == "Analyze the following content..."

    def test_get_prompts_not_found(self, cosmos_service):
        """Should raise if subcategory has no prompts."""
        cosmos_service.prompts_container.query_items = Mock(return_value=[])

        with pytest.raises(CosmosServiceError):
            cosmos_service.get_prompts("missing-subcategory")

    def test_get_prompt_metadata_success(self, cosmos_service):
        """Should return prompt metadata document."""
        prompt_data = {
            "id": "analysis-subcategory",
            "type": "prompt_subcategory",
            "analysis_model": "gpt-5.1",
            "prompts": {"v1": "Analyze..."}
        }
        cosmos_service.prompts_container.query_items = Mock(return_value=[prompt_data])

        result = cosmos_service.get_prompt_metadata("analysis-subcategory")

        assert result["id"] == "analysis-subcategory"
        assert result["analysis_model"] == "gpt-5.1"


@pytest.mark.unit
class TestCosmosServiceErrorHandling:
    """Test error handling and edge cases."""
    
    @pytest.mark.parametrize("status_code", [401, 403, 429, 500, 503])
    def test_handles_cosmos_exception_on_read(self, cosmos_service, status_code):
        """Should wrap Cosmos exceptions in CosmosServiceError."""
        from azure.cosmos.exceptions import CosmosHttpResponseError
        
        cosmos_service.jobs_container.read_item.side_effect = CosmosHttpResponseError(
            status_code=status_code,
            message="Read failed"
        )
        
        # Execute & Verify
        with pytest.raises(CosmosServiceError):
            cosmos_service.get_job_by_id("test-id")
    
    def test_handles_cosmos_exception_on_upsert(self, cosmos_service, sample_job_data):
        """Should wrap Cosmos exceptions in CosmosServiceError on upsert."""
        job_id = sample_job_data["id"]
        sample_job_data["_etag"] = "etag-1"
        cosmos_service.get_job_by_id = Mock(return_value=sample_job_data)
        cosmos_service.jobs_container.replace_item.side_effect = RuntimeError("Upsert failed")
        
        # Execute & Verify
        with pytest.raises(CosmosServiceError):
            cosmos_service.update_job_status(job_id, "processing")
    
@pytest.mark.unit
class TestCosmosServiceDataIntegrity:
    """Test data validation and integrity checks."""

    def test_timestamps_are_updated(self, cosmos_service, sample_job_data):
        """Should update timestamps on job modification."""
        job_id = sample_job_data["id"]
        sample_job_data["_etag"] = "etag-1"
        cosmos_service.get_job_by_id = Mock(return_value=sample_job_data)
        cosmos_service.jobs_container.replace_item = Mock(return_value=sample_job_data)

        cosmos_service.update_job_status(job_id, "processing")

        replaced_item = cosmos_service.jobs_container.replace_item.call_args.kwargs.get("body")
        assert "updated_at" in replaced_item


@pytest.mark.parametrize("exception_type", [CosmosHttpResponseError, CosmosResourceNotFoundError])
def test_missing_cosmos_job_returns_none(cosmos_service, exception_type):
    cosmos_service.jobs_container.read_item.side_effect = exception_type(status_code=404, message="Not found")
    assert cosmos_service.get_job_by_id("expired-job") is None
