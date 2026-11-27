import copy
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from azure.cosmos.exceptions import CosmosHttpResponseError

from jobs.file_progress import FileProgress
from jobs.job_records import JobRecords, ProcessingClaimLost


def fixture():
    job = {
        "id": "job",
        "type": "job",
        "_etag": "1",
        "processing_generation": "g",
        "documents": [
            {"id": "one", "status": "uploaded"},
            {"id": "two", "status": "uploaded"},
        ],
    }
    cosmos = Mock()
    cosmos.replace_if_current = JobRecords.replace_if_current.__get__(cosmos)
    cosmos.parse_expiry = JobRecords.parse_expiry
    cosmos.get_job_by_id.side_effect = lambda _: copy.deepcopy(job)
    cosmos.jobs_container.replace_item.side_effect = lambda **kw: job.update(kw["body"]) or kw["body"]
    now = datetime(2026, 11, 14, tzinfo=UTC)
    state = FileProgress(
        cosmos,
        {"job_id": "job", "generation": "g", "document_id": "one"},
        now=lambda: now,
    )
    return job, cosmos, state


def test_duplicate_activity_cannot_claim_a_live_source():
    _, _, state = fixture()
    token, source, _ = state.claim_file()
    assert source["id"] == "one"
    assert state.claim_file()[1] is None
    state.release_file_claim(token, status="processed", text_path="source.txt")
    assert state.claim_file()[1] is None


@pytest.mark.parametrize(
    "updates",
    [
        {"deleted": True},
        {"processing_generation": "new"},
        {"document_draft": True},
        {"expires_at": "2026-11-13T00:00:00Z"},
    ],
)
def test_old_activity_cannot_publish_after_generation_deletion_or_expiry(updates):
    job, _, state = fixture()
    token, _, _ = state.claim_file()
    job.update(updates)
    with pytest.raises(ProcessingClaimLost):
        state.release_file_claim(token, status="processed")


def test_conflict_reloads_manifest_preserving_other_source_progress():
    job, cosmos, state = fixture()
    token, _, _ = state.claim_file()
    first = True

    def replace(**kw):
        nonlocal first
        if first:
            first = False
            job["documents"][1]["status"] = "processed"
            raise CosmosHttpResponseError(status_code=412)
        job.update(kw["body"])
        return kw["body"]

    cosmos.jobs_container.replace_item.side_effect = replace
    state.release_file_claim(token, status="processed")
    assert [d["status"] for d in job["documents"]] == ["processed", "processed"]


def test_expired_activity_cannot_overwrite_replacement_owner():
    job, _, state = fixture()
    token, _, _ = state.claim_file()
    job["documents"][0]["activity_claim"]["expires_at"] = (
        state.now() - timedelta(seconds=1)
    ).isoformat()
    replacement, _, _ = state.claim_file()
    assert replacement != token
    with pytest.raises(ProcessingClaimLost):
        state.release_file_claim(token, status="processed")


def test_checkpoint_keeps_claim_until_activity_releases_it():
    job, _, state = fixture()
    token, _, _ = state.claim_file()
    state.save_file_checkpoint(token, speech_submission_started="started")
    file = job["documents"][0]
    assert file["activity_claim"]["token"] == token
    assert file["speech_submission_started"] == "started"

    state.release_file_claim(token, speech_job_id="speech-id")
    file = job["documents"][0]
    assert "activity_claim" not in file
    assert file["status"] == "processing"
    assert file["speech_job_id"] == "speech-id"


def test_artifact_registration_is_idempotent_and_requires_file_ownership():
    job, _, state = fixture()
    token, _, _ = state.claim_file()
    state.register_text_artifact(token, "source.txt")
    state.register_text_artifact(token, "source.txt")
    assert job["processing_artifact_paths"] == ["source.txt"]

    state.release_file_claim(token)
    with pytest.raises(ProcessingClaimLost):
        state.register_text_artifact(token, "late.txt")
    assert job["processing_artifact_paths"] == ["source.txt"]
