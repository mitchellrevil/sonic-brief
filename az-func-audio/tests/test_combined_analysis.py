"""Publication and attribution across file recovery and bounded evidence reduction."""

from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from jobs.combined_analysis import CombinedAnalysis, MODEL_INPUT_CHARACTERS
from jobs.job_records import ProcessingClaimLost
from test_file_processing_checkpoints import fixture


def combined_fixture(content=("Speaker 1: 10", "Speaker 1: 12")):
    job, records, progress = fixture()
    job["prompt_subcategory_id"] = "meeting"
    config = SimpleNamespace(
        storage_account_url="https://storage", storage_recordings_container="recordings"
    )
    prefix = "https://storage/recordings/"
    contents = {}
    for number, (file, text) in enumerate(zip(job["documents"], content), 1):
        file.update(
            source_id=f"D{number}",
            file_name="meeting.txt",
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
    records.get_prompts.return_value = "Review forecasts"
    records.get_prompt_metadata.return_value = {}
    records.get_inference_catalog.return_value = {
        "default_model": "test",
        "models": [{"key": "test", "provider": "responses"}],
    }
    model = Mock()
    return job, contents, CombinedAnalysis(progress, config, blobs, model)


@pytest.mark.asyncio
async def test_single_recording_transcript_remains_readable_when_the_model_fails():
    job, contents, combined = combined_fixture()
    job["documents"] = [job["documents"][0]]
    plan = combined.collect()
    assert contents[job["transcription_file_path"]] == "Speaker 1: 10"
    combined.model.analyze_conversation.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await combined.publish(plan["transcript"], plan["parts"][0])
    assert job["transcription_file_path"] == job["documents"][0]["text_path"]
    assert not job.get("analysis_file_path")


@pytest.mark.asyncio
async def test_partial_publication_then_recovery_replaces_stale_analysis():
    job, contents, combined = combined_fixture()
    second = job["documents"][1]
    second.update(
        status="processing_failed", failure={"reason": "Temporarily unavailable"}
    )
    plan = combined.collect()
    combined.model.analyze_conversation.return_value = {
        "analysis_text": "[D1] forecasts 10.\n## Conflicting information\nOnly one source is available."
    }
    await combined.publish(plan["transcript"], plan["parts"][0])
    job["analysis_text"] = "Edited partial brief"
    old = job["analysis_file_path"]
    assert "Not included. Temporarily unavailable" in contents[old]
    assert "[D2]" not in contents[job["transcription_file_path"]]
    job.update(
        status="queued",
        processing_generation="recovery",
        analysis_attempts=[{"analysis_file_path": old}],
    )
    combined.progress.command["generation"] = "recovery"
    second = job["documents"][1]
    second.update(status="processed", failure=None)
    plan = combined.collect()
    assert job["analysis_file_path"] == old
    combined.model.analyze_conversation.return_value = {
        "analysis_text": "## Conflicting information\n[D1] forecasts 10 and [D2] forecasts 12."
    }
    await combined.publish(plan["transcript"], plan["parts"][0])
    request = combined.model.analyze_conversation.call_args.kwargs
    assert "Speaker labels are local" in request["context"]["user_prompt"]
    assert request["conversation"].index("[D1]") < request["conversation"].index("[D2]")
    assert "Not included" not in contents[job["analysis_file_path"]]
    assert job["analysis_file_path"] != old and not job["analysis_attempts"]
    assert job["analysis_text"] is None
    assert old in job["processing_artifact_paths"]
    with pytest.raises(ProcessingClaimLost):
        await combined.publish(plan["transcript"], plan["parts"][0])


def test_total_failure_makes_no_model_call():
    job, _, combined = combined_fixture()
    for file in job["documents"]:
        file["status"] = "processing_failed"
    assert combined.collect() is None
    assert job["status"] == "failed"
    combined.model.analyze_conversation.assert_not_called()


def test_oversized_file_boundaries_and_summary_citations():
    job, contents, combined = combined_fixture(("First source. " * 14000, "second"))
    plan = combined.collect()
    parts = plan["parts"]
    assert len(parts) > 2
    assert all("First source" not in value for value in parts)
    assert all(
        len(combined._section(part, job)[0]) <= MODEL_INPUT_CHARACTERS // 2
        for part in parts
    )
    assert len(job["processing_artifact_paths"]) == 1
    combined.model.analyze_conversation.return_value = {
        "analysis_text": "A conclusion without a source"
    }
    with pytest.raises(ValueError, match="source references"):
        combined.summarise(parts[:2])
    combined.model.analyze_conversation.return_value = {
        "analysis_text": "Repeated evidence [D1]."
    }
    summary = combined.summarise(parts[:2])
    assert contents[combined._url(summary["artifact"])] == "Repeated evidence [D1]."


@pytest.mark.asyncio
async def test_generation_changed_during_model_call_cannot_publish():
    job, contents, combined = combined_fixture()
    plan = combined.collect()

    def supersede(**request):
        job["processing_generation"] = "new"
        return {"analysis_text": "## Conflicting information\n[D1] 10 and [D2] 12"}

    combined.model.analyze_conversation.side_effect = supersede
    with pytest.raises(ProcessingClaimLost):
        await combined.publish(plan["transcript"], plan["parts"][0])
    assert "analysis_file_path" not in job
