"""Deterministic replay tests for the unified RunJobPipeline and PollSourceExtraction workflows."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.contracts import (
    BriefOutcomeStatus,
    BriefResult,
    EvidenceChunk,
    EvidenceManifest,
    JobPipelineInput,
    PipelineMode,
    ReanalysisOptions,
    SourceOutcome,
    SourcePollInput,
    SourceStepResult,
)
from core.retry import (
    MODEL_RETRY,
    PERSISTENCE_RETRY,
    POLL_CONTINUE_AS_NEW_THRESHOLD,
    SPEECH_RETRY,
)
from services.evidence_builder import pack_evidence_batches
from workflows.orchestrators import poll_source_extraction, run_job_pipeline


def make_context(input_payload):
    return SimpleNamespace(
        get_input=lambda: input_payload,
        call_activity=Mock(side_effect=lambda name, value: (name, value)),
        call_sub_orchestrator=Mock(
            side_effect=lambda name, value: SimpleNamespace(
                source_id=value["source_id"], result=SourceOutcome.READY
            )
        ),
        call_activity_with_retry=Mock(
            side_effect=lambda name, retry, value: (name, retry, value)
        ),
        task_any=list,
        task_all=Mock(side_effect=lambda tasks: tasks),
        create_timer=Mock(side_effect=lambda deadline: deadline),
        continue_as_new=Mock(),
        current_utc_datetime=datetime(2026, 11, 14, tzinfo=timezone.utc),
    )


def test_initial_pipeline_fans_out_sources_condenses_with_model_retry_and_publishes():
    pipeline = JobPipelineInput(
        mode=PipelineMode.INITIAL,
        job_id="job-1",
        generation="gen-1",
        pending_source_ids=("one", "two", "three"),
        max_active_sources=2,
        max_active_summaries=2,
    )
    ctx = make_context(pipeline.to_dict())
    flow = run_job_pipeline(ctx)

    first, second = next(flow)
    assert [first.source_id, second.source_id] == ["one", "two"]
    slow, third = flow.send(second)
    assert slow is first and third.source_id == "three"
    assert flow.send(third) == [first]

    name, retry, payload = flow.send(first)
    assert name == "BuildJobEvidence"
    assert retry is PERSISTENCE_RETRY
    assert payload == {"job_id": "job-1", "generation": "gen-1"}

    manifest = EvidenceManifest(
        transcript_ref="a" * 32 + "___SYS___transcription.txt",
        chunks=(
            EvidenceChunk(artifact="b" * 32 + "___SYS___evidence.txt", sources=("D1",), char_count=30_000),
            EvidenceChunk(artifact="c" * 32 + "___SYS___evidence.txt", sources=("D2",), char_count=30_000),
            EvidenceChunk(artifact="d" * 32 + "___SYS___evidence.txt", sources=("D3",), char_count=30_000),
        ),
    )
    condense_tasks = flow.send(manifest.to_dict())
    assert len(condense_tasks) == 2
    assert all(task[0] == "CondenseEvidence" and task[1] is MODEL_RETRY for task in condense_tasks)

    round2 = flow.send(
        [
            EvidenceChunk(artifact="e" * 32 + "___SYS___evidence.txt", sources=("D1", "D2"), char_count=12_000).to_dict(),
            EvidenceChunk(artifact="f" * 32 + "___SYS___evidence.txt", sources=("D3",), char_count=12_000).to_dict(),
        ]
    )
    assert len(round2) == 1
    assert round2[0][0] == "CondenseEvidence"
    assert round2[0][1] is MODEL_RETRY

    final_chunk = EvidenceChunk(
        artifact="0" * 32 + "___SYS___evidence.txt",
        sources=("D1", "D2", "D3"),
        char_count=10_000,
    )
    brief_call = flow.send([final_chunk.to_dict()])
    assert brief_call[0] == "GenerateJobBrief"
    assert brief_call[1] is MODEL_RETRY
    assert brief_call[2]["mode"] == PipelineMode.INITIAL
    assert brief_call[2]["evidence_chunk"]["artifact"] == final_chunk.artifact

    with pytest.raises(StopIteration):
        flow.send(BriefResult(status=BriefOutcomeStatus.COMPLETED, output_job_id="job-1").to_dict())


def test_reanalysis_uses_the_same_pipeline_and_records_exact_permanent_failure():
    options = ReanalysisOptions(operation_id="op-1", correlation_id="corr-1", instructions="Be brief")
    pipeline = JobPipelineInput(
        mode=PipelineMode.REANALYSIS,
        job_id="job-1",
        generation="op-1",
        reanalysis=options,
    )
    ctx = make_context(pipeline.to_dict())
    flow = run_job_pipeline(ctx)

    name, retry, payload = next(flow)
    assert name == "GenerateJobBrief"
    assert retry is MODEL_RETRY
    assert payload["mode"] == PipelineMode.REANALYSIS
    assert payload["reanalysis"]["operation_id"] == "op-1"
    assert not ctx.call_sub_orchestrator.called

    exact_failure = {
        "code": "configuration",
        "reason": "The service cannot access the file or selected template.",
        "retryable": False,
        "next_action": "Contact support.",
    }
    fail_name, fail_retry, fail_payload = flow.send(
        BriefResult(status=BriefOutcomeStatus.FAILED, failure=exact_failure).to_dict()
    )
    assert fail_name == "RecordPipelineFailure"
    assert fail_retry is PERSISTENCE_RETRY
    assert fail_payload["scope"] == "reanalysis"
    assert fail_payload["failure"] == exact_failure


def test_reanalysis_finalizes_lock_in_separate_retryable_step_and_preserves_published_brief():
    options = ReanalysisOptions(operation_id="op-2", correlation_id="corr-2")
    pipeline = JobPipelineInput(
        mode=PipelineMode.REANALYSIS,
        job_id="job-1",
        generation="op-2",
        reanalysis=options,
    )
    ctx = make_context(pipeline.to_dict())
    flow = run_job_pipeline(ctx)

    brief_name, brief_retry, _ = next(flow)
    assert brief_name == "GenerateJobBrief"
    assert brief_retry is MODEL_RETRY

    fin_name, fin_retry, fin_payload = flow.send(
        BriefResult(
            status=BriefOutcomeStatus.COMPLETED,
            output_job_id="job-out",
            attempt_number=2,
        ).to_dict()
    )
    assert fin_name == "FinalizeReanalysis"
    assert fin_retry is PERSISTENCE_RETRY
    assert fin_payload["job_id"] == "job-1"
    assert fin_payload["output_job_id"] == "job-out"
    assert fin_payload["attempt_number"] == 2
    assert fin_payload["reanalysis"]["operation_id"] == "op-2"

    # Even if FinalizeReanalysis exhausts retries, the published brief is never marked failed.
    with pytest.raises(StopIteration):
        flow.throw(RuntimeError("cosmos lock delete failed"))
    called_names = [call.args[0] for call in ctx.call_activity_with_retry.call_args_list]
    assert called_names == ["GenerateJobBrief", "FinalizeReanalysis"]


def test_poll_source_uses_progressive_backoff_and_continue_as_new():
    poll_input = SourcePollInput(job_id="job-1", generation="gen-1", source_id="src-1")
    ctx = make_context(poll_input.to_dict())
    flow = poll_source_extraction(ctx)

    delays = []
    step = next(flow)
    for tick in range(POLL_CONTINUE_AS_NEW_THRESHOLD):
        assert step[0] == "ExtractSourceText"
        assert step[1] is SPEECH_RETRY
        deadline = flow.send(SourceStepResult(status=SourceOutcome.WAITING).to_dict())
        delays.append(int((deadline - ctx.current_utc_datetime).total_seconds()))
        if tick == POLL_CONTINUE_AS_NEW_THRESHOLD - 1:
            with pytest.raises(StopIteration):
                flow.send(None)
        else:
            step = flow.send(None)

    assert delays[:6] == [10, 15, 30, 30, 60, 60]
    ctx.continue_as_new.assert_called_once_with(
        {
            "job_id": "job-1",
            "generation": "gen-1",
            "source_id": "src-1",
            "poll_attempt": POLL_CONTINUE_AS_NEW_THRESHOLD,
        }
    )


def test_storage_interruption_settles_one_source_without_failing_siblings():
    poll_input = SourcePollInput(job_id="job-1", generation="gen-1", source_id="src-1")
    ctx = make_context(poll_input.to_dict())
    flow = poll_source_extraction(ctx)
    next(flow)
    name, retry, payload = flow.throw(RuntimeError("checkpoint outage"))
    assert name == "RecordPipelineFailure"
    assert retry is PERSISTENCE_RETRY
    assert payload["scope"] == "source"
    assert payload["source_id"] == "src-1"

    with pytest.raises(StopIteration) as finished:
        flow.send(SourceOutcome.FAILED)
    assert finished.value.value == SourceOutcome.FAILED


def test_pack_evidence_batches_packs_multiple_small_chunks_into_one_llm_call():
    small_chunks = [
        EvidenceChunk(file_id=f"f{i}", offset=0, length=10_000, char_count=12_000)
        for i in range(4)
    ]
    batches = pack_evidence_batches(small_chunks, budget=60_000)
    assert len(batches) == 1
    assert len(batches[0]) == 4


def test_summary_failure_reports_safe_code_instead_of_exception_text(monkeypatch, caplog):
    from services.evidence_builder import EvidenceSummaryError
    from workflows import activities

    builder = Mock()
    builder.condense_chunks.side_effect = EvidenceSummaryError("empty_summary", "private example transcript")
    monkeypatch.setattr(activities.container, "evidence_builder", lambda: builder)
    with pytest.raises(RuntimeError, match="Could not condense job evidence") as failed:
        activities.condense_evidence({"job_id": "job", "generation": "g", "chunks": []})
    assert failed.value.__suppress_context__
    assert any(getattr(record, "error.type", None) == "empty_summary" for record in caplog.records)
    assert "private example transcript" not in caplog.text
