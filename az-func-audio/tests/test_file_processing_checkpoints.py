"""Tests for JobStore source claims, ETag contention recovery, and artifact registration."""

import copy
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from azure.cosmos.exceptions import CosmosHttpResponseError

from core.errors import ClaimLostError
from storage.job_store import JobStore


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
    now = datetime(2026, 11, 14, tzinfo=UTC)
    store = JobStore.__new__(JobStore)
    store.now = lambda: now
    store.jobs_container = Mock()
    store.jobs_container.read_item.side_effect = lambda **kw: copy.deepcopy(job)
    store.jobs_container.replace_item.side_effect = (
        lambda **kw: job.update(kw["body"]) or copy.deepcopy(job)
    )
    return job, store


def test_duplicate_activity_cannot_claim_a_live_source():
    _, store = fixture()
    token, source, _ = store.claim_source("job", "g", "one")
    assert source["id"] == "one"
    assert store.claim_source("job", "g", "one")[1] is None
    store.release_source_claim("job", "g", "one", token, status="processed", text_path="source.txt")
    assert store.claim_source("job", "g", "one")[1] is None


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
    job, store = fixture()
    token, _, _ = store.claim_source("job", "g", "one")
    job.update(updates)
    with pytest.raises(ClaimLostError):
        store.release_source_claim("job", "g", "one", token, status="processed")


def test_conflict_reloads_manifest_preserving_other_source_progress():
    job, store = fixture()
    token, _, _ = store.claim_source("job", "g", "one")
    first = True

    def replace(**kw):
        nonlocal first
        if first:
            first = False
            job["documents"][1]["status"] = "processed"
            raise CosmosHttpResponseError(status_code=412)
        job.update(kw["body"])
        return copy.deepcopy(job)

    store.jobs_container.replace_item.side_effect = replace
    store.release_source_claim("job", "g", "one", token, status="processed")
    assert [d["status"] for d in job["documents"]] == ["processed", "processed"]


def test_expired_activity_cannot_overwrite_replacement_owner():
    job, store = fixture()
    token, _, _ = store.claim_source("job", "g", "one")
    job["documents"][0]["activity_claim"]["expires_at"] = (
        store.now() - timedelta(seconds=1)
    ).isoformat()
    replacement, _, _ = store.claim_source("job", "g", "one")
    assert replacement != token
    with pytest.raises(ClaimLostError):
        store.release_source_claim("job", "g", "one", token, status="processed")


def test_checkpoint_keeps_claim_until_activity_releases_it():
    job, store = fixture()
    token, _, _ = store.claim_source("job", "g", "one")
    store.save_source_checkpoint("job", "g", "one", token, speech_submission_started="started")
    file = job["documents"][0]
    assert file["activity_claim"]["token"] == token
    assert file["speech_submission_started"] == "started"

    store.release_source_claim("job", "g", "one", token, speech_job_id="speech-id")
    file = job["documents"][0]
    assert "activity_claim" not in file
    assert file["status"] == "processing"
    assert file["speech_job_id"] == "speech-id"


def test_artifact_registration_is_idempotent_and_requires_file_ownership():
    job, store = fixture()
    token, _, _ = store.claim_source("job", "g", "one")
    store.register_source_artifact("job", "g", "one", token, "source.txt")
    store.register_source_artifact("job", "g", "one", token, "source.txt")
    assert job["processing_artifact_paths"] == ["source.txt"]

    store.release_source_claim("job", "g", "one", token)
    with pytest.raises(ClaimLostError):
        store.register_source_artifact("job", "g", "one", token, "late.txt")
    assert job["processing_artifact_paths"] == ["source.txt"]
