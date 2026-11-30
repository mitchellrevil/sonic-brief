"""Tests for reanalysis brief generation via the unified BriefGenerator service."""

from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from core.contracts import (
    BriefOutcomeStatus,
    BriefRequest,
    PipelineMode,
    ReanalysisOptions,
)
from services.brief_generator import BriefGenerator
from storage.artifact_store import ArtifactStore, build_reanalysis_blob_name


def inference_catalog() -> dict:
    return {
        "version": "test",
        "default_model": "default",
        "models": [
            {
                "key": "default",
                "deployment": "gpt-test",
                "provider": "responses",
                "parameters": {},
            }
        ],
    }


def build_brief_generator(job_store: Mock):
    config = Mock(
        storage_recordings_container="recordingscontainer",
        storage_account_url="https://storage.blob.core.windows.net",
        speaker_identification_model="gpt-5.6-luna",
    )
    blobs = Mock()
    blobs.download_text_from_blob.return_value = "Transcribed text"
    blobs.upload_text.return_value = (
        "https://storage.blob.core.windows.net/recordings/analysis.md"
    )
    model = Mock()
    model.analyze_conversation.return_value = {"analysis_text": "Analysis output"}

    job_store.get_reanalysis_operation.return_value = {
        "id": "operation-1",
        "status": "running",
    }
    job_store.now = lambda: datetime.now(UTC)
    job_store.get_prompts.return_value = "Summarise this meeting"
    job_store.get_prompt_metadata.return_value = {}
    job_store.get_inference_catalog.return_value = inference_catalog()

    artifacts = ArtifactStore(config, blobs, job_store)
    service = BriefGenerator(
        job_store=job_store,
        artifact_store=artifacts,
        config=config,
        model_client=model,
    )
    return service, blobs, model


def original_job() -> dict:
    return {
        "id": "job-1",
        "file_path": "https://storage.blob.core.windows.net/recordings/test/audio.mp3",
        "transcription_file_path": "https://storage.blob.core.windows.net/recordings/test/transcript.txt",
        "prompt_subcategory_id": "sub-1",
        "prompt_category_id": "cat-1",
        "status": "completed",
    }


def reanalysis_request(job_id="job-1", operation_id="op-1", **options) -> BriefRequest:
    return BriefRequest(
        mode=PipelineMode.REANALYSIS,
        job_id=job_id,
        generation=operation_id,
        reanalysis=ReanalysisOptions(
            operation_id=operation_id,
            correlation_id=operation_id,
            **options,
        ),
    )


def test_operation_id_makes_the_analysis_artifact_name_deterministic():
    operation_id = "12345678-1234-5678-1234-567812345678"

    first = build_reanalysis_blob_name(
        "https://storage.blob.core.windows.net/recordings/test/audio.mp3",
        operation_id=operation_id,
    )
    second = build_reanalysis_blob_name(
        "https://storage.blob.core.windows.net/recordings/test/audio.mp3",
        operation_id=operation_id,
    )

    assert first == second
    assert first == "test/audio__SYS___reprocess_operation_1234567812345678.md"


@pytest.mark.asyncio
async def test_reprocess_commits_against_the_latest_job_document():
    store = Mock()
    store.get_job_by_id.return_value = original_job()
    store.commit_reanalysis_result.return_value = ({"id": "job-1", "status": "completed"}, 2)
    service, blobs, _ = build_brief_generator(store)

    outcome = await service.generate_and_publish(
        reanalysis_request(operation_id="operation-1", instructions="Focus on decisions")
    )

    assert outcome.status == BriefOutcomeStatus.COMPLETED
    assert outcome.attempt_number == 2
    uploaded_blob_name = blobs.upload_text.call_args.args[1]
    assert uploaded_blob_name.endswith("audio__SYS___reprocess_operation_operation1.md")
    commit = store.commit_reanalysis_result.call_args
    assert commit.args == ("job-1",)
    assert commit.kwargs["analysis_attempt"]["reprocess_operation_id"] == "operation-1"
    # Finalization (marking succeeded & releasing lock) runs in its own retryable activity.
    store.mark_reanalysis_succeeded.assert_not_called()
    store.release_reanalysis_lock.assert_not_called()


@pytest.mark.asyncio
async def test_redelivery_after_committed_brief_skips_model_and_preserves_output():
    store = Mock()
    job = {
        **original_job(),
        "analysis_attempts": [
            {
                "attempt": 2,
                "analysis_file_path": "https://storage/existing.md",
                "reprocess_operation_id": "operation-1",
            }
        ],
    }
    store.get_job_by_id.return_value = job
    service, blobs, model = build_brief_generator(store)
    store.get_reanalysis_operation.return_value = {
        "id": "operation-1",
        "status": "running",
    }

    outcome = await service.generate_and_publish(
        reanalysis_request(operation_id="operation-1")
    )

    assert outcome.status == BriefOutcomeStatus.COMPLETED
    assert outcome.output_job_id == "job-1"
    assert outcome.attempt_number == 2
    model.analyze_conversation.assert_not_called()
    blobs.upload_text.assert_not_called()
    store.commit_reanalysis_result.assert_not_called()


@pytest.mark.asyncio
async def test_redelivery_after_succeeded_operation_skips_model_completely():
    store = Mock()
    service, blobs, model = build_brief_generator(store)
    store.get_reanalysis_operation.return_value = {
        "id": "operation-1",
        "status": "succeeded",
        "output_job_id": "job-output",
        "analysis_attempt_number": 3,
    }

    outcome = await service.generate_and_publish(
        reanalysis_request(operation_id="operation-1")
    )

    assert outcome.status == BriefOutcomeStatus.COMPLETED
    assert outcome.output_job_id == "job-output"
    assert outcome.attempt_number == 3
    model.analyze_conversation.assert_not_called()
    blobs.upload_text.assert_not_called()


@pytest.mark.asyncio
async def test_aborted_operation_cancels_late_durable_execution():
    store = Mock()
    service, blobs, model = build_brief_generator(store)
    store.get_reanalysis_operation.return_value = {
        "id": "operation-1",
        "status": "failed",
    }

    outcome = await service.generate_and_publish(
        reanalysis_request(operation_id="operation-1")
    )

    assert outcome.status == BriefOutcomeStatus.CANCELLED
    model.analyze_conversation.assert_not_called()
    blobs.upload_text.assert_not_called()


def test_finalize_reanalysis_activity_marks_succeeded_and_releases_lock(monkeypatch):
    import services.brief_generator as brief_module
    import workflows.activities as activities_module
    from core.contracts import ReanalysisFinalization

    emitted = Mock()
    monkeypatch.setattr(brief_module, "emit_feature", emitted)
    store = Mock()
    monkeypatch.setattr(activities_module.container, "_job_store", store)

    options = ReanalysisOptions(
        operation_id="op-9",
        correlation_id="op-9",
        user_id="user-1",
    )
    payload = ReanalysisFinalization(
        job_id="job-1",
        output_job_id="job-out",
        attempt_number=2,
        reanalysis=options,
    ).to_dict()

    activities_module.finalize_reanalysis(payload)

    store.mark_reanalysis_succeeded.assert_called_once_with(
        "op-9", output_job_id="job-out", analysis_attempt_number=2
    )
    store.release_reanalysis_lock.assert_called_once_with("job-1", "op-9")
    assert emitted.call_count == 1
    assert emitted.call_args.args == ("reprocessing", "succeeded")


@pytest.mark.asyncio
async def test_create_new_job_uses_a_stable_id_and_completes_the_original():
    store = Mock()
    store.get_job_by_id.return_value = original_job()
    store.create_job_if_missing.side_effect = lambda job: job
    store.commit_reanalysis_result.side_effect = lambda job_id, **kwargs: (
        {"id": job_id, "status": "completed"},
        1,
    )
    service, _, _ = build_brief_generator(store)

    first = await service.generate_and_publish(
        reanalysis_request(operation_id="operation-2", create_new_job=True)
    )
    second = await service.generate_and_publish(
        reanalysis_request(operation_id="operation-2", create_new_job=True)
    )

    assert first.output_job_id == second.output_job_id
    assert first.output_job_id != "job-1"
    completion_calls = [
        call
        for call in store.update_job_status.call_args_list
        if call.args[:2] == ("job-1", "completed")
    ]
    assert len(completion_calls) == 2
    assert all(call.kwargs["analysis_in_progress"] is False for call in completion_calls)


@pytest.mark.asyncio
async def test_reprocessed_clone_keeps_teams_source_and_owns_its_enriched_transcript():
    store = Mock()
    job = {
        **original_job(),
        "source": {"kind": "teams", "event_id": "event-1"},
        "teams_event_id": "event-1",
        "pre_session_form_data": {"chair": "Jane"},
    }
    store.get_job_by_id.return_value = job
    store.create_job_if_missing.side_effect = lambda target: target
    store.commit_reanalysis_result.side_effect = lambda job_id, **kwargs: (
        {"id": job_id, **kwargs["job_updates"]},
        1,
    )
    service, blobs, model = build_brief_generator(store)
    store.get_prompt_metadata.return_value = {"speaker_identification_enabled": True}
    blobs.download_text_from_blob.return_value = "--- Speaker 1 @ 00:00:00.120 ---\nHello"
    model_response = Mock(
        output_text='{"speakers":[{"speaker_id":"1","name":"Jane","confidence":1}]}'
    )
    model._get_provider.return_value.client.responses.create.return_value = model_response
    blobs.upload_text.side_effect = lambda container, name, text: f"https://storage/recordings/{name}"

    outcome = await service.generate_and_publish(
        reanalysis_request(operation_id="op-3", create_new_job=True)
    )

    assert outcome.status == BriefOutcomeStatus.COMPLETED
    clone = store.create_job_if_missing.call_args.args[0]
    assert clone["source"] == job["source"]
    assert clone["pre_session_form_data"] == job["pre_session_form_data"]
    updates = store.commit_reanalysis_result.call_args.kwargs["job_updates"]
    assert updates["transcription_file_path"].endswith(
        "audio__SYS___reprocess_operation_op3_transcript.txt"
    )
    assert updates["transcription_file_path"] != job["transcription_file_path"]
    assert updates["transcription_revision"]
    assert updates["speaker_identification"]["applied"] is True
    assert "Speaker 1: Jane @" in model.analyze_conversation.call_args.kwargs["conversation"]
    blobs.upload_text_to_blob.assert_not_called()


@pytest.mark.asyncio
async def test_reprocess_still_analyses_the_original_text_if_speaker_enrichment_fails():
    store = Mock()
    store.get_job_by_id.return_value = original_job()
    store.commit_reanalysis_result.return_value = ({"id": "job-1", "status": "completed"}, 1)
    service, blobs, model = build_brief_generator(store)
    store.get_prompt_metadata.return_value = {"speaker_identification_enabled": True}
    transcript = "--- Speaker 1 @ 00:00:00.120 ---\nHello"
    blobs.download_text_from_blob.return_value = transcript
    model._get_provider.side_effect = RuntimeError("Provider unavailable")

    outcome = await service.generate_and_publish(reanalysis_request(operation_id="op-4"))

    assert outcome.status == BriefOutcomeStatus.COMPLETED
    assert model.analyze_conversation.call_args.kwargs["conversation"] == transcript
    updates = store.commit_reanalysis_result.call_args.kwargs["job_updates"]
    assert updates["speaker_identification"]["reason"] == "enrichment_failed"
    assert "transcription_file_path" not in updates
    assert blobs.upload_text.call_count == 1


@pytest.mark.asyncio
async def test_document_clone_preserves_sources_and_saves_subsequent_analysis():
    job = {
        **original_job(),
        "documents": [
            {
                "id": "one",
                "source_id": "D1",
                "file_name": "budget.txt",
                "status": "processed",
                "text_file_path": "https://storage/cached.txt",
                "processing_retry_count": 1,
            },
            {
                "id": "two",
                "source_id": "D2",
                "file_name": "empty.txt",
                "status": "processing_failed",
                "processing_retry_count": 1,
                "failure": {"retryable": False, "reason": "No readable text"},
            },
        ],
    }
    store = Mock()
    store.get_job_by_id.return_value = job
    store.create_job_if_missing.side_effect = lambda target: target
    store.commit_reanalysis_result.side_effect = lambda job_id, **kwargs: (
        {"id": job_id, **kwargs["job_updates"]},
        1,
    )
    service, blobs, model = build_brief_generator(store)
    model.analyze_conversation.return_value = {
        "analysis_text": "Budget reviewed."
    }

    result = await service.generate_and_publish(
        reanalysis_request(operation_id="clone", create_new_job=True)
    )
    assert result.status == BriefOutcomeStatus.COMPLETED
    clone = store.create_job_if_missing.call_args.args[0]
    assert clone["documents"] == job["documents"]
    assert clone["documents"] is not job["documents"]
    assert clone["documents"][1]["failure"] is not job["documents"][1]["failure"]

    store.get_job_by_id.return_value = clone
    result = await service.generate_and_publish(
        reanalysis_request(job_id=clone["id"], operation_id="again")
    )
    assert result.status == BriefOutcomeStatus.COMPLETED
    assert model.analyze_conversation.call_args.kwargs["context"]["user_prompt"] == "Summarise this meeting"
    assert blobs.upload_text.call_args.args[2] == "Budget reviewed."
