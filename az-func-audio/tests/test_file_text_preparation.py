import copy
from types import SimpleNamespace
from unittest.mock import Mock

from transcripts.prepare_file import PrepareFileText
from jobs.job_records import JobRecords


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
    cosmos = Mock()
    cosmos.replace_if_current = JobRecords.replace_if_current.__get__(cosmos)
    cosmos.parse_expiry = JobRecords.parse_expiry
    cosmos.get_job_by_id.side_effect = lambda _: copy.deepcopy(job)
    cosmos.jobs_container.replace_item.side_effect = (
        lambda **kw: job.update(kw["body"]) or kw["body"]
    )
    service = PrepareFileText(
        cosmos=cosmos,
        config=SimpleNamespace(
            storage_account_url="https://storage",
            storage_recordings_container="recordings",
        ),
        storage=Mock(),
        document_text_extractor=Mock(),
        speech=Mock(),
        get_analysis_model=Mock(),
    )
    return job, service, {"job_id": "job", "generation": "g", "document_id": "one"}


def test_speech_submission_is_persisted_and_polling_reuses_it():
    job, service, command = fixture()
    service.speech.submit_transcription_job.return_value = "speech-id"
    service.speech.poll_batch.side_effect = [
        {"status": "Running"},
        {"status": "Succeeded"},
    ]
    service.speech.get_results.return_value = "Speaker 1: evidence"
    assert service.prepare_file_text(command) == "waiting"
    assert job["documents"][0]["speech_job_id"] == "speech-id"
    assert service.prepare_file_text(command) == "waiting"
    assert service.prepare_file_text(command) == "processed"
    assert service.prepare_file_text(command) == "processed"
    service.speech.submit_transcription_job.assert_called_once()
    service.storage.upload_text.assert_called_once()
    assert service.speech.poll_batch.call_count == 2


def test_uncertain_submission_is_not_automatically_repeated():
    job, service, command = fixture()
    job["documents"][0]["speech_submission_started"] = "2026-11-14T00:00:00+00:00"
    assert service.prepare_file_text(command) == "processing_failed"
    assert not job["documents"][0]["failure"]["retryable"]
    service.speech.submit_transcription_job.assert_not_called()


def test_submission_timeout_does_not_offer_an_unsafe_repeat():
    job, service, command = fixture()
    service.speech.submit_transcription_job.side_effect = TimeoutError("response lost")
    assert service.prepare_file_text(command) == "processing_failed"
    assert not job["documents"][0]["failure"]["retryable"]
    assert job["documents"][0]["speech_submission_started"]


def test_rejected_submission_can_be_retried_without_uncertain_state():
    from transcripts.speech import TranscriptionServiceError

    job, service, command = fixture()
    service.speech.submit_transcription_job.side_effect = TranscriptionServiceError(
        "throttled", status_code=429
    )
    assert service.prepare_file_text(command) == "processing_failed"
    assert job["documents"][0]["failure"]["retryable"]
    assert job["documents"][0]["speech_submission_started"] is None


def test_document_failure_does_not_change_successful_sibling():
    job, service, command = fixture("pdf")
    job["documents"].append(
        {"id": "two", "status": "processed", "text_path": "saved.txt"}
    )
    service.document_text_extractor.process_file.side_effect = ValueError(
        "encrypted document"
    )
    assert service.prepare_file_text(command) == "processing_failed"
    assert job["documents"][1]["text_path"] == "saved.txt"
    assert not job["documents"][0]["failure"]["retryable"]


def test_large_extracted_source_is_preserved_for_sectioned_analysis():
    job, service, command = fixture("txt")
    service.document_text_extractor.process_file.return_value = "evidence " * 30000
    assert service.prepare_file_text(command) == "processed"
    assert job["documents"][0]["text_path"] in job["processing_artifact_paths"]
    assert len(service.storage.upload_text.call_args.kwargs["text_content"]) > 200000


def test_stale_generation_does_not_touch_speech():
    job, service, command = fixture()
    job["processing_generation"] = "new"
    assert service.prepare_file_text(command) == "cancelled"
    service.speech.submit_transcription_job.assert_not_called()


def test_untrusted_input_never_reaches_speech():
    job, service, run = fixture()
    job["documents"][0]["file_path"] = "https://other/recordings/input.mp3"
    assert service.prepare_file_text(run) == "processing_failed"
    assert not job["documents"][0]["failure"]["retryable"]
    service.speech.submit_transcription_job.assert_not_called()


def test_interrupted_fast_transcription_uses_saved_speech_result():
    job, service, run = fixture()
    job["documents"][0].update(fast_result_path="https://storage/recordings/output.json",
                               speech_submission_started="started")
    service.storage.download_text_from_blob.return_value = '{"phrases": [{"text": "Hello"}]}'
    service.speech.get_results.return_value = "Hello"
    assert service.prepare_file_text(run) == "processed"
    service.speech.submit_transcription_job.assert_not_called()
    service.speech.poll_batch.assert_not_called()


def test_empty_document_fails_before_analysis():
    job, service, run = fixture("txt")
    service.document_text_extractor.process_file.return_value = " "
    assert service.prepare_file_text(run) == "processing_failed"
    assert job["documents"][0]["failure"]["code"] == "no_text"
    service.storage.upload_text.assert_not_called()


def test_pending_files_exclude_completed_and_failed_files():
    job, service, command = fixture()
    job["documents"].extend(
        [
            {"id": "two", "status": "processing"},
            {"id": "three", "status": "processed"},
            {"id": "four", "status": "processing_failed"},
        ]
    )
    from jobs.file_progress import FileProgress
    from jobs.job_records import ProcessingClaimLost
    import pytest

    progress = FileProgress(service.cosmos, command)
    assert progress.files_to_prepare() == ["one", "two"]
    job["processing_generation"] = "new"
    with pytest.raises(ProcessingClaimLost):
        progress.files_to_prepare()


def test_text_artifact_is_registered_before_upload_failure():
    job, service, command = fixture("txt")
    service.document_text_extractor.process_file.return_value = "Evidence"

    def fail_upload(**kwargs):
        assert job["processing_artifact_paths"]
        raise TimeoutError("upload timeout")

    service.storage.upload_text.side_effect = fail_upload
    assert service.prepare_file_text(command) == "processing_failed"
    assert "text_path" not in job["documents"][0]
    assert job["documents"][0]["failure"]["retryable"]


def test_late_writer_cannot_overwrite_winner_bytes():
    from datetime import datetime, timedelta, UTC

    job, service, command = fixture("txt")
    service.document_text_extractor.process_file.side_effect = [
        "stale text",
        "winning text",
    ]
    contents = {}

    def upload(container_name, blob_name, text_content):
        if text_content == "stale text":
            job["documents"][0]["activity_claim"]["expires_at"] = (
                datetime.now(UTC) - timedelta(seconds=1)
            ).isoformat()
            assert service.prepare_file_text(command) == "processed"
        contents["https://storage/recordings/" + blob_name] = text_content

    service.storage.upload_text.side_effect = upload
    service.storage.delete_candidate.side_effect = contents.pop
    assert service.prepare_file_text(command) == "processed"
    winner = job["documents"][0]["text_path"]
    assert contents == {winner: "winning text"}


def test_late_manual_retry_downloads_an_already_finished_speech_job():
    job, service, run = fixture()
    job["documents"][0].update(
        speech_started_at="2020-01-01T00:00:00+00:00", speech_job_id="known"
    )
    service.speech.poll_batch.return_value = {"status": "Succeeded"}
    service.speech.get_results.return_value = "Recovered evidence"
    assert service.prepare_file_text(run) == "processed"
    service.speech.submit_transcription_job.assert_not_called()


def test_slow_speech_call_keeps_its_claim(monkeypatch):
    from datetime import timedelta
    from time import sleep
    from jobs import file_progress

    monkeypatch.setattr(file_progress, "FILE_CLAIM_DURATION", timedelta(seconds=1))
    job, service, command = fixture()

    def slow_submission(*args, **kwargs):
        sleep(1.3)
        assert service.prepare_file_text(command) == "waiting"
        return "accepted"

    service.speech.submit_transcription_job.side_effect = slow_submission
    assert service.prepare_file_text(command) == "waiting"
    assert job["documents"][0]["speech_job_id"] == "accepted"
    service.speech.submit_transcription_job.assert_called_once()
