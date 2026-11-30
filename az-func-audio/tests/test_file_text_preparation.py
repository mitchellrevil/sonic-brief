"""Tests for SourceExtractor single-step document extraction and Speech polling."""

import copy
from datetime import UTC, datetime, timedelta
from time import sleep
from types import SimpleNamespace
from unittest.mock import Mock

from core.contracts import SourceOutcome, SourcePollInput
from services.source_extractor import SourceExtractor
from storage.artifact_store import ArtifactStore
from storage.job_store import JobStore


def fixture(extension="mp3"):
    job = {
        "id": "job",
        "type": "job",
        "_etag": "1",
        "processing_generation": "g",
        "documents": [
            {
                "id": "one",
                "source_id": "D1",
                "status": "uploaded",
                "file_name": f"input.{extension}",
                "file_path": f"https://storage/recordings/input.{extension}",
            }
        ],
    }
    config = SimpleNamespace(
        storage_account_url="https://storage",
        storage_recordings_container="recordings",
        speaker_identification_model="gpt-5.6-luna",
    )
    store = JobStore.__new__(JobStore)
    store.config = config
    store.now = lambda: datetime.now(UTC)
    store.jobs_container = Mock()
    store.jobs_container.read_item.side_effect = lambda **kw: copy.deepcopy(job)
    store.jobs_container.replace_item.side_effect = (
        lambda **kw: job.update(kw["body"]) or copy.deepcopy(job)
    )
    store.get_prompt_metadata = Mock(return_value={})

    blobs = Mock()
    artifact_store = ArtifactStore(config, blobs, store)
    service = SourceExtractor(
        job_store=store,
        artifact_store=artifact_store,
        config=config,
        document_extractor=Mock(),
        speech=Mock(),
        get_analysis_model=Mock(),
    )
    request = SourcePollInput(job_id="job", generation="g", source_id="one")
    return job, service, blobs, request


def test_speech_submission_is_persisted_and_polling_reuses_it():
    job, service, blobs, request = fixture()
    service.speech.submit_transcription_job.return_value = "speech-id"
    service.speech.poll_batch.side_effect = [
        {"status": "Running"},
        {"status": "Succeeded"},
    ]
    service.speech.get_results.return_value = "Speaker 1: evidence"
    assert service.extract_step(request).status == SourceOutcome.WAITING
    assert job["documents"][0]["speech_job_id"] == "speech-id"
    assert service.extract_step(request).status == SourceOutcome.WAITING
    assert service.extract_step(request).status == SourceOutcome.READY
    assert service.extract_step(request).status == SourceOutcome.READY
    service.speech.submit_transcription_job.assert_called_once()
    blobs.upload_text.assert_called_once()
    assert service.speech.poll_batch.call_count == 2


def test_uncertain_submission_is_not_automatically_repeated():
    job, service, _, request = fixture()
    job["documents"][0]["speech_submission_started"] = "2026-11-14T00:00:00+00:00"
    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert not job["documents"][0]["failure"]["retryable"]
    service.speech.submit_transcription_job.assert_not_called()


def test_submission_timeout_does_not_offer_an_unsafe_repeat():
    job, service, _, request = fixture()
    service.speech.submit_transcription_job.side_effect = TimeoutError("response lost")
    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert not job["documents"][0]["failure"]["retryable"]
    assert job["documents"][0]["speech_submission_started"]


def test_rejected_submission_can_be_retried_without_uncertain_state():
    from transcripts.speech import TranscriptionServiceError

    job, service, _, request = fixture()
    service.speech.submit_transcription_job.side_effect = TranscriptionServiceError(
        "throttled", status_code=429
    )
    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert job["documents"][0]["failure"]["retryable"]
    assert job["documents"][0]["speech_submission_started"] is None


def test_document_failure_does_not_change_successful_sibling():
    job, service, _, request = fixture("pdf")
    job["documents"].append(
        {"id": "two", "status": "processed", "text_path": "saved.txt"}
    )
    service.document_extractor.process_file.side_effect = ValueError("encrypted document")
    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert job["documents"][1]["text_path"] == "saved.txt"
    assert not job["documents"][0]["failure"]["retryable"]


def test_unexpected_source_failure_logs_only_identifiers_and_exception_type(monkeypatch):
    job, service, _, request = fixture("docx")
    service.document_extractor.process_file.side_effect = KeyError("private metadata")
    logger = Mock()
    monkeypatch.setattr("services.source_extractor.logger", logger)

    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert job["documents"][0]["failure"]["code"] == "unknown"
    logger.warning.assert_called_once_with(
        "file_preparation_failed", job_id="job", document_id="one", error_type="KeyError"
    )


def test_large_extracted_source_is_preserved_for_sectioned_analysis():
    job, service, blobs, request = fixture("txt")
    service.document_extractor.process_file.return_value = "evidence " * 30000
    assert service.extract_step(request).status == SourceOutcome.READY
    assert job["documents"][0]["text_path"] in job["processing_artifact_paths"]
    assert len(blobs.upload_text.call_args.kwargs["text_content"]) > 200000


def test_stale_generation_does_not_touch_speech():
    job, service, _, request = fixture()
    job["processing_generation"] = "new"
    assert service.extract_step(request).status == SourceOutcome.CANCELLED
    service.speech.submit_transcription_job.assert_not_called()


def test_untrusted_input_never_reaches_speech():
    job, service, _, request = fixture()
    job["documents"][0]["file_path"] = "https://other/recordings/input.mp3"
    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert not job["documents"][0]["failure"]["retryable"]
    service.speech.submit_transcription_job.assert_not_called()


def test_interrupted_fast_transcription_uses_saved_speech_result():
    job, service, blobs, request = fixture()
    job["documents"][0].update(
        fast_result_path="https://storage/recordings/output.json",
        speech_submission_started="started",
    )
    blobs.download_text_from_blob.return_value = '{"phrases": [{"text": "Hello"}]}'
    service.speech.get_results.return_value = "Hello"
    assert service.extract_step(request).status == SourceOutcome.READY
    service.speech.submit_transcription_job.assert_not_called()
    service.speech.poll_batch.assert_not_called()


def test_empty_document_fails_before_analysis():
    job, service, blobs, request = fixture("txt")
    service.document_extractor.process_file.return_value = " "
    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert job["documents"][0]["failure"]["code"] == "no_text"
    blobs.upload_text.assert_not_called()


def test_text_artifact_is_registered_before_upload_failure():
    job, service, blobs, request = fixture("txt")
    service.document_extractor.process_file.return_value = "Evidence"

    def fail_upload(**kwargs):
        assert job["processing_artifact_paths"]
        raise TimeoutError("upload timeout")

    blobs.upload_text.side_effect = fail_upload
    assert service.extract_step(request).status == SourceOutcome.FAILED
    assert "text_path" not in job["documents"][0]
    assert job["documents"][0]["failure"]["retryable"]


def test_late_writer_cannot_overwrite_winner_bytes():
    job, service, blobs, request = fixture("txt")
    service.document_extractor.process_file.side_effect = [
        "stale text",
        "winning text",
    ]
    contents = {}

    def upload(container_name, blob_name, text_content):
        if text_content == "stale text":
            job["documents"][0]["activity_claim"]["expires_at"] = (
                datetime.now(UTC) - timedelta(seconds=1)
            ).isoformat()
            assert service.extract_step(request).status == SourceOutcome.READY
        contents["https://storage/recordings/" + blob_name] = text_content

    blobs.upload_text.side_effect = upload
    blobs.delete_candidate.side_effect = contents.pop
    assert service.extract_step(request).status == SourceOutcome.READY
    winner = job["documents"][0]["text_path"]
    assert contents == {winner: "winning text"}


def test_late_manual_retry_downloads_an_already_finished_speech_job():
    job, service, _, request = fixture()
    job["documents"][0].update(
        speech_started_at="2020-01-01T00:00:00+00:00", speech_job_id="known"
    )
    service.speech.poll_batch.return_value = {"status": "Succeeded"}
    service.speech.get_results.return_value = "Recovered evidence"
    assert service.extract_step(request).status == SourceOutcome.READY
    service.speech.submit_transcription_job.assert_not_called()


def test_slow_speech_call_keeps_its_claim(monkeypatch):
    from storage import job_store as job_store_module

    monkeypatch.setattr(job_store_module, "FILE_CLAIM_DURATION", timedelta(seconds=1))
    job, service, _, request = fixture()

    def slow_submission(*args, **kwargs):
        sleep(1.3)
        assert service.extract_step(request).status == SourceOutcome.WAITING
        return "accepted"

    service.speech.submit_transcription_job.side_effect = slow_submission
    assert service.extract_step(request).status == SourceOutcome.WAITING
    assert job["documents"][0]["speech_job_id"] == "accepted"
    service.speech.submit_transcription_job.assert_called_once()
