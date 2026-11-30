"""Queue admission to the unified Durable pipeline."""

import copy
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from storage.job_store import JobStore, decode_upload_command
from triggers.ingest import dispatch_upload


def recording():
    return {
        "id": "recording",
        "type": "job",
        "_etag": "etag-1",
        "status": "queued",
        "file_name": "call.wav",
        "file_path": "https://storage/recordings/call.wav",
        "audio_duration_minutes": 5,
    }


def store_for(job):
    store = JobStore.__new__(JobStore)
    store.config = SimpleNamespace(
        pipeline_max_active_sources=2,
        pipeline_max_active_summaries=2,
    )
    store.now = lambda: datetime.now(UTC)
    store.get_job_by_id = Mock(side_effect=lambda _: copy.deepcopy(job))
    store.replace_if_current = Mock(
        side_effect=lambda updated: job.update(updated) or copy.deepcopy(job)
    )
    return store


@pytest.mark.asyncio
@pytest.mark.parametrize("with_manifest", [False, True])
async def test_all_uploads_start_the_same_instance_on_redelivery(with_manifest):
    job = recording()
    store = store_for(job)
    command = {
        "schema_version": 1,
        "job_id": job["id"],
        "file_path": "https://untrusted/other.wav",
    }
    if with_manifest:
        job.update(
            processing_generation="g",
            processing_workflow="mixed_files_v1",
            documents=[
                {"id": "one", "status": "uploaded"},
                {"id": "two", "status": "uploaded"},
            ],
        )
        command["generation"] = "g"
    client = AsyncMock()
    client.get_status.side_effect = [None, Mock()]
    for _ in range(2):
        await dispatch_upload(json.dumps(command).encode(), client, store)

    generation = job["processing_generation"]
    expected_sources = ["one", "two"] if with_manifest else ["recording"]
    client.start_new.assert_awaited_once_with(
        "RunJobPipeline",
        f"recording-{generation}",
        {
            "mode": "initial",
            "job_id": "recording",
            "generation": generation,
            "pending_source_ids": expected_sources,
            "max_active_sources": 2,
            "max_active_summaries": 2,
        },
    )
    assert store.replace_if_current.call_count == int(not with_manifest)
    if not with_manifest:
        assert job["documents"][0]["file_path"] == job["file_path"]
        assert job["documents"][0]["source_id"] == "D1"


@pytest.mark.parametrize(
    "changes",
    [
        {"deleted": True},
        {"document_draft": True},
        {"type": "operation"},
        {"status": "failed"},
        {"status": "completed"},
        {"status": "analysing", "processing_finished_generation": "recording"},
        {"status": "analysing", "analysis_file_path": "already-completed.md"},
        {"processing_generation": "new"},
        {"expires_at": "2000-01-01T00:00:00Z"},
    ],
)
def test_ineligible_or_superseded_delivery_does_no_work(changes):
    store = store_for({**recording(), **changes})
    assert store.prepare_upload_run({"job_id": "recording"}) is None
    store.replace_if_current.assert_not_called()


@pytest.mark.parametrize(
    "body", [[], {}, {"schema_version": 2}, {"schema_version": 1, "job_id": 42}]
)
def test_invalid_command_is_rejected(body):
    with pytest.raises(ValueError):
        decode_upload_command(json.dumps(body))


@pytest.mark.parametrize(
    "checkpoint,field,expected",
    [
        ({"transcription_file_path": "saved"}, "text_path", "saved"),
        ({"transcription_id": "batch-id"}, "speech_job_id", "batch-id"),
        ({"transcription_id": "fast_old"}, "status", "processing_failed"),
        ({}, "status", "processing_failed"),
    ],
)
def test_interrupted_recording_reuses_checkpoint_or_explains_uncertain_submission(
    checkpoint, field, expected
):
    job = dict(recording(), status="transcribing", manual_retry_count=1, **checkpoint)
    store_for(job).prepare_upload_run({"job_id": job["id"]})
    source = job["documents"][0]
    assert source[field] == expected
    assert source["processing_retry_count"] == 1
    if source["status"] == "processing_failed":
        assert not source["failure"]["retryable"]


def test_conflicting_update_reloads_before_starting():
    job = recording()
    store = store_for(job)

    def replace(updated):
        job.update(deleted=True)
        return None

    store.replace_if_current.side_effect = replace
    assert store.prepare_upload_run({"job_id": job["id"]}) is None


def test_function_registration_has_queue_and_no_blob_admission(monkeypatch):
    import function_app

    monkeypatch.setattr(function_app.app, "functions_bindings", None)
    bindings = [
        b
        for fn in function_app.app.get_functions()
        for b in json.loads(fn.get_function_json())["bindings"]
    ]
    assert not any(b["type"] == "blobTrigger" for b in bindings)
    assert any(
        b["type"] == "queueTrigger" and b["queueName"] == "recording-processing"
        for b in bindings
    )


def test_legacy_lease_defers_migration_until_expiry():
    job = recording()
    job["processing_claim"] = {
        "expires_at": (datetime.now(UTC) + timedelta(minutes=2)).isoformat()
    }
    store = store_for(job)
    command = {"job_id": job["id"]}
    assert store.prepare_upload_run(command) is None
    store.replace_if_current.assert_not_called()
    job["processing_claim"]["expires_at"] = datetime.now(UTC).isoformat()
    result = store.prepare_upload_run(command)
    assert result is not None and result.job_id == job["id"]
