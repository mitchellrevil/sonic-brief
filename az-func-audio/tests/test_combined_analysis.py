"""Tests for EvidenceBuilder and BriefGenerator across recovery and evidence condensation."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.contracts import (
    BriefOutcomeStatus,
    BriefRequest,
    CondenseRequest,
    PipelineMode,
)
from core.errors import TransientPipelineError
from services.brief_generator import BriefGenerator
from services.evidence_builder import EvidenceBuilder, MODEL_INPUT_CHARACTERS
from storage.artifact_store import ArtifactStore
from test_file_processing_checkpoints import fixture


def combined_fixture(content=("Speaker 1: 10", "Speaker 1: 12")):
    job, store = fixture()
    job["prompt_subcategory_id"] = "meeting"
    config = SimpleNamespace(
        storage_account_url="https://storage", storage_recordings_container="recordings"
    )
    store.config = config
    prefix = "https://storage/recordings/"
    contents = {}
    for number, (file, text) in enumerate(zip(job["documents"], content), 1):
        file.update(
            source_id=f"D{number}",
            file_name=f"meeting-{number}.txt",
            status="processed",
            text_path=prefix + file["id"],
        )
        contents[file["text_path"]] = text
    blobs = Mock()
    blobs.download_text_from_blob.side_effect = contents.get
    blobs.upload_text.side_effect = lambda container, name, text: contents.update(
        {prefix + name: text}
    )
    blobs.upload_stream.side_effect = lambda container, name, stream: contents.update(
        {prefix + name: stream.read().decode()}
    )
    blobs.read_text_range.side_effect = (
        lambda path, offset, size: contents[path]
        .encode()[offset : offset + size]
        .decode()
    )
    store.get_prompts = Mock(return_value="Review forecasts")
    store.get_prompt_metadata = Mock(return_value={})
    store.get_inference_catalog = Mock(
        return_value={
            "default_model": "test",
            "models": [{"key": "test", "provider": "responses"}],
        }
    )
    model = Mock()
    artifacts = ArtifactStore(config, blobs, store)
    evidence = EvidenceBuilder(job_store=store, artifact_store=artifacts, model_client=model)
    brief = BriefGenerator(
        job_store=store, artifact_store=artifacts, config=config, model_client=model
    )
    return job, contents, evidence, brief, artifacts, model


@pytest.mark.asyncio
async def test_single_recording_transcript_remains_readable_when_the_model_fails():
    job, contents, evidence, brief, _, model = combined_fixture()
    job["documents"] = [job["documents"][0]]
    manifest = evidence.build_evidence("job", "g")
    assert contents[job["transcription_file_path"]] == "Speaker 1: 10"
    model.analyze_conversation.side_effect = TimeoutError()
    with pytest.raises(TransientPipelineError):
        await brief.generate_and_publish(
            BriefRequest(
                mode=PipelineMode.INITIAL,
                job_id="job",
                generation="g",
                transcript_ref=manifest.transcript_ref,
                evidence_chunk=manifest.chunks[0],
            )
        )
    assert job["transcription_file_path"] == job["documents"][0]["text_path"]
    assert not job.get("analysis_file_path")


@pytest.mark.asyncio
async def test_partial_publication_then_recovery_replaces_stale_analysis():
    job, contents, evidence, brief, _, model = combined_fixture()
    second = job["documents"][1]
    second.update(
        status="processing_failed", failure={"reason": "Temporarily unavailable"}
    )
    manifest = evidence.build_evidence("job", "g")
    model.analyze_conversation.return_value = {
        "analysis_text": "The available forecast is 10."
    }
    first_outcome = await brief.generate_and_publish(
        BriefRequest(
            mode=PipelineMode.INITIAL,
            job_id="job",
            generation="g",
            transcript_ref=manifest.transcript_ref,
            evidence_chunk=manifest.chunks[0],
        )
    )
    assert first_outcome.status == BriefOutcomeStatus.COMPLETED
    job["analysis_text"] = "Edited partial brief"
    old = job["analysis_file_path"]
    assert contents[old] == "The available forecast is 10."
    assert "meeting-2.txt" not in contents[job["transcription_file_path"]]

    job.update(
        status="queued",
        processing_generation="recovery",
        analysis_attempts=[{"analysis_file_path": old}],
    )
    second = job["documents"][1]
    second.update(status="processed", failure=None)
    manifest = evidence.build_evidence("job", "recovery")
    assert job["analysis_file_path"] == old
    model.analyze_conversation.return_value = {
        "analysis_text": "The forecasts are 10 and 12."
    }
    recovery_request = BriefRequest(
        mode=PipelineMode.INITIAL,
        job_id="job",
        generation="recovery",
        transcript_ref=manifest.transcript_ref,
        evidence_chunk=manifest.chunks[0],
    )
    second_outcome = await brief.generate_and_publish(recovery_request)
    assert second_outcome.status == BriefOutcomeStatus.COMPLETED

    request = model.analyze_conversation.call_args.kwargs
    assert request["context"]["user_prompt"] == "Review forecasts"
    assert request["conversation"].index("meeting-1.txt") < request["conversation"].index("meeting-2.txt")
    assert contents[job["analysis_file_path"]] == "The forecasts are 10 and 12."
    assert job["analysis_file_path"] != old and not job["analysis_attempts"]
    assert job["analysis_text"] is None
    assert old in job["processing_artifact_paths"]

    # Re-running the finished generation cleanly cancels without failing.
    replay_outcome = await brief.generate_and_publish(recovery_request)
    assert replay_outcome.status == BriefOutcomeStatus.CANCELLED


def test_total_failure_makes_no_model_call():
    job, _, evidence, _, _, model = combined_fixture()
    for file in job["documents"]:
        file["status"] = "processing_failed"
    assert evidence.build_evidence("job", "g") is None
    assert job["status"] == "failed"
    model.analyze_conversation.assert_not_called()


def test_oversized_file_boundaries_and_summary_retry():
    job, contents, evidence, _, artifacts, model = combined_fixture(
        ("First source. " * 14000, "second")
    )
    manifest = evidence.build_evidence("job", "g")
    chunks = manifest.chunks
    assert len(chunks) > 2
    assert all(
        len(evidence.read_chunk(chunk, job, "job", "g")[0])
        <= MODEL_INPUT_CHARACTERS // 2
        for chunk in chunks
    )
    assert len(job["processing_artifact_paths"]) == 1
    model.analyze_conversation.side_effect = [
        {"analysis_text": "a" * MODEL_INPUT_CHARACTERS},
        {"analysis_text": "Repeated evidence."},
    ]
    summary = evidence.condense_chunks(
        CondenseRequest(job_id="job", generation="g", chunks=chunks[:2])
    )
    assert (
        contents[artifacts.run_artifact_url("job", "g", summary.artifact)]
        == "Repeated evidence."
    )


@pytest.mark.asyncio
async def test_generation_changed_during_model_call_cannot_publish():
    job, _, evidence, brief, _, model = combined_fixture()
    manifest = evidence.build_evidence("job", "g")

    def supersede(**request):
        job["processing_generation"] = "new"
        return {"analysis_text": "## Conflicting information\n[D1] 10 and [D2] 12"}

    model.analyze_conversation.side_effect = supersede
    outcome = await brief.generate_and_publish(
        BriefRequest(
            mode=PipelineMode.INITIAL,
            job_id="job",
            generation="g",
            transcript_ref=manifest.transcript_ref,
            evidence_chunk=manifest.chunks[0],
        )
    )
    assert outcome.status == BriefOutcomeStatus.CANCELLED
    assert "analysis_file_path" not in job


@pytest.mark.asyncio
async def test_saves_both_files_under_selected_prompt_without_extra_sections():
    job, contents, evidence, brief, _, model = combined_fixture()
    manifest = evidence.build_evidence("job", "g")
    report = '{"forecasts":[10,12]}'
    brief.job_store.get_prompts.return_value = "Return one JSON object."
    model.analyze_conversation.return_value = {"analysis_text": report}
    request = BriefRequest(mode=PipelineMode.INITIAL, job_id="job", generation="g",
                           transcript_ref=manifest.transcript_ref, evidence_chunk=manifest.chunks[0])
    outcome = await brief.generate_and_publish(request)
    assert outcome.status == BriefOutcomeStatus.COMPLETED
    model.analyze_conversation.assert_called_once()
    inputs = model.analyze_conversation.call_args.kwargs
    assert inputs["context"]["user_prompt"] == "Return one JSON object."
    assert "Speaker 1: 10" in inputs["conversation"]
    assert "Speaker 1: 12" in inputs["conversation"]
    assert contents[job["analysis_file_path"]] == report


@pytest.mark.asyncio
async def test_provider_rejection_returns_retryable_failure_and_safe_metadata(monkeypatch):
    job, _, evidence, brief, _, model = combined_fixture()
    manifest = evidence.build_evidence("job", "g")
    rejection = ValueError("invalid request")
    rejection.status_code = 400
    rejection.code = "integer_below_min_value"
    rejection.param = "max_output_tokens"
    model.analyze_conversation.side_effect = rejection
    log = Mock()
    monkeypatch.setattr("services.brief_generator.logger", log)
    request = BriefRequest(mode=PipelineMode.INITIAL, job_id="job", generation="g",
                           transcript_ref=manifest.transcript_ref, evidence_chunk=manifest.chunks[0])
    outcome = await brief.generate_and_publish(request)
    assert outcome.status == BriefOutcomeStatus.FAILED
    assert outcome.failure["code"] == "analysis_generation_failed"
    assert outcome.failure["retryable"]
    assert all(file["status"] == "processed" for file in job["documents"])
    log.error.assert_called_once_with(
        "file_analysis_publish.failed", job_id="job", stage="generate_analysis",
        **{"error.type": "ValueError.integer_below_min_value.max_output_tokens", "http.response.status_code": 400},
    )
