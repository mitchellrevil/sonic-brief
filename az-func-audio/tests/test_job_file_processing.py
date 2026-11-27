from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from jobs.file_workflow import analyse_uploaded_files, wait_for_file_text


def context():
    return SimpleNamespace(
        get_input=lambda: {"job_id": "job", "generation": "generation"},
        call_activity=Mock(side_effect=lambda name, value: (name, value)),
        call_sub_orchestrator=Mock(
            side_effect=lambda name, value: SimpleNamespace(
                file=value["document_id"], result="processed"
            )
        ),
        call_activity_with_retry=Mock(
            side_effect=lambda name, retry, value: (name, value)
        ),
        task_any=list,
        task_all=Mock(side_effect=lambda tasks: tasks),
        create_timer=Mock(side_effect=lambda deadline: deadline),
        current_utc_datetime=datetime(2026, 11, 14, tzinfo=timezone.utc),
    )


def test_waits_for_every_file_before_one_combined_analysis():
    ctx = context()
    flow = analyse_uploaded_files(ctx)
    assert next(flow)[0] == "ListPendingFiles"
    first, second = flow.send(["one", "two", "three"])
    assert [first.file, second.file] == ["one", "two"]
    slow, third = flow.send(second)
    assert slow is first and third.file == "three"
    assert flow.send(third) == [first]
    assert flow.send(first)[0] == "CollectFileEvidence"
    assert flow.send({"transcript": "saved", "parts": ["a", "b", "c"]}) == [
        ("SummariseFileEvidence", {**ctx.get_input(), "parts": group})
        for group in [["a", "b"], ["c"]]
    ]
    assert flow.send(["ab", "c"])[0][0] == "SummariseFileEvidence"
    assert flow.send(["abc"]) == (
        "PublishFileAnalysis",
        {**ctx.get_input(), "transcript": "saved", "evidence": "abc"},
    )


def test_waiting_uses_durable_timer_and_resumes_same_file():
    ctx = context()
    flow = wait_for_file_text(ctx)
    first = next(flow)
    deadline = flow.send("waiting")
    assert (deadline - ctx.current_utc_datetime).total_seconds() == 30
    assert flow.send(None) == first
    try:
        flow.send("processing_failed")
    except StopIteration as result:
        assert result.value == "processing_failed"
    else:
        raise AssertionError("A failed source must finish without blocking siblings")


def test_cancelled_or_obsolete_batch_does_not_schedule_work():
    ctx = context()
    flow = analyse_uploaded_files(ctx)
    next(flow)
    try:
        flow.send(None)
    except StopIteration:
        pass
    assert not ctx.call_sub_orchestrator.called
    assert ctx.call_activity_with_retry.call_count == 1


def test_storage_interruption_can_settle_one_child_without_failing_siblings():
    ctx = context()
    flow = wait_for_file_text(ctx)
    next(flow)
    assert flow.throw(RuntimeError("checkpoint outage"))[0] == "RecordFileInterruption"
    import pytest

    with pytest.raises(StopIteration) as finished:
        flow.send("processing_failed")
    assert finished.value.value == "processing_failed"
