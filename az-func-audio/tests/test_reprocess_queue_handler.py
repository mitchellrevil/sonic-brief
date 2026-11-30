"""Tests for StartJobReanalysis queue admission and failure telemetry."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import azure.durable_functions as df
import pytest

from core.contracts import FailureReport, FailureScope, ReanalysisOptions
from triggers.ingest import decode_reanalysis_command, dispatch_reanalysis
from workflows.activities import record_pipeline_failure


def raw_command(**extra) -> bytes:
    payload = {
        "operation_id": "operation-1",
        "correlation_id": "correlation-1",
        "job_id": "job-1",
        **extra,
    }
    return json.dumps(payload).encode("utf-8")


def job_store_mock() -> Mock:
    store = Mock()
    store.claim_reanalysis_operation.return_value = {
        "id": "operation-1",
        "job_id": "job-1",
        "status": "running",
    }
    return store


def test_function_listens_to_the_fixed_reprocess_queue():
    import function_app

    reprocess_function = next(
        function
        for function in function_app.app.get_functions()
        if function.get_function_name() == "StartJobReanalysis"
    )
    queue_trigger = next(
        binding
        for binding in reprocess_function.get_bindings()
        if binding.type == "queueTrigger"
    )

    assert queue_trigger.queue_name == "analysis-reprocess"


def test_command_validation_happens_at_the_queue_boundary():
    with pytest.raises(ValueError, match="valid JSON"):
        decode_reanalysis_command(b"not-json")
    with pytest.raises(ValueError, match="operation_id"):
        decode_reanalysis_command(b'{"job_id":"job-1"}')


@pytest.mark.asyncio
async def test_claimed_reanalysis_starts_unified_pipeline_once():
    store = job_store_mock()
    client = AsyncMock()
    client.get_status.return_value = None

    await dispatch_reanalysis(raw_command(), client, store, dequeue_count=1)

    client.start_new.assert_awaited_once()
    name, instance_id, payload = client.start_new.call_args.args
    assert name == "RunJobPipeline"
    assert instance_id == "reanalysis-operation-1"
    assert payload["mode"] == "reanalysis"
    assert payload["job_id"] == "job-1"
    assert payload["reanalysis"]["operation_id"] == "operation-1"


@pytest.mark.asyncio
async def test_duplicate_delivery_is_skipped_before_starting_orchestration():
    store = job_store_mock()
    store.claim_reanalysis_operation.return_value = None
    client = AsyncMock()

    await dispatch_reanalysis(raw_command(), client, store, dequeue_count=1)

    client.start_new.assert_not_awaited()


@pytest.mark.asyncio
async def test_terminated_orchestration_fails_operation_and_releases_lock():
    store = job_store_mock()
    store.mark_reanalysis_failed.return_value = {"status": "failed"}
    client = AsyncMock()
    client.get_status.return_value = SimpleNamespace(
        runtime_status=df.OrchestrationRuntimeStatus.Failed
    )

    await dispatch_reanalysis(raw_command(), client, store, dequeue_count=2)

    store.mark_reanalysis_failed.assert_called_once()
    store.release_reanalysis_lock.assert_called_once_with("job-1", "operation-1")


@pytest.mark.asyncio
async def test_transient_durable_outage_marks_retrying_and_keeps_lock_before_final_delivery():
    store = job_store_mock()
    client = AsyncMock()
    client.get_status.side_effect = RuntimeError("durable hub unavailable")

    with pytest.raises(RuntimeError, match="durable hub unavailable"):
        await dispatch_reanalysis(raw_command(), client, store, dequeue_count=1)

    store.mark_reanalysis_retrying.assert_called_once_with(
        "operation-1", "durable hub unavailable"
    )
    store.mark_reanalysis_failed.assert_not_called()
    store.release_reanalysis_lock.assert_not_called()


@pytest.mark.asyncio
async def test_final_delivery_durable_outage_marks_failed_and_releases_lock(monkeypatch):
    import services.brief_generator as brief_module

    emitted = Mock()
    monkeypatch.setattr(brief_module, "emit_feature", emitted)
    store = job_store_mock()
    store.mark_reanalysis_failed.return_value = {"status": "failed"}
    client = AsyncMock()
    client.get_status.side_effect = RuntimeError("durable hub unavailable")

    with pytest.raises(RuntimeError, match="durable hub unavailable"):
        await dispatch_reanalysis(
            raw_command(user_id=str(uuid.uuid4())), client, store, dequeue_count=2
        )

    store.mark_reanalysis_failed.assert_called_once_with(
        "operation-1", "durable hub unavailable"
    )
    store.release_reanalysis_lock.assert_called_once_with("job-1", "operation-1")
    assert emitted.call_count == 1
    assert emitted.call_args.args == ("reprocessing", "failed")


@pytest.mark.asyncio
async def test_lost_start_new_response_preserves_lock_when_durable_accepted_instance():
    store = job_store_mock()
    client = AsyncMock()
    client.get_status.side_effect = [
        None,
        SimpleNamespace(runtime_status=df.OrchestrationRuntimeStatus.Running),
    ]
    client.start_new.side_effect = TimeoutError("response lost after accept")

    await dispatch_reanalysis(raw_command(), client, store, dequeue_count=2)

    store.mark_reanalysis_retrying.assert_not_called()
    store.mark_reanalysis_failed.assert_not_called()
    store.release_reanalysis_lock.assert_not_called()


@pytest.mark.asyncio
async def test_lost_start_new_confirmed_absent_on_final_delivery_releases_lock():
    store = job_store_mock()
    store.mark_reanalysis_failed.return_value = {"status": "failed"}
    client = AsyncMock()
    client.get_status.side_effect = [None, None]
    client.start_new.side_effect = RuntimeError("start rejected")

    with pytest.raises(RuntimeError, match="start rejected"):
        await dispatch_reanalysis(raw_command(), client, store, dequeue_count=2)

    store.mark_reanalysis_failed.assert_called_once_with(
        "operation-1", "start rejected"
    )
    store.release_reanalysis_lock.assert_called_once_with("job-1", "operation-1")


@pytest.mark.asyncio
async def test_completed_orchestration_with_succeeded_operation_only_releases_lock(monkeypatch):
    import services.brief_generator as brief_module

    emitted = Mock()
    monkeypatch.setattr(brief_module, "emit_feature", emitted)
    store = job_store_mock()
    store.get_reanalysis_operation.return_value = {
        "id": "operation-1",
        "status": "succeeded",
    }
    client = AsyncMock()
    client.get_status.return_value = SimpleNamespace(
        runtime_status=df.OrchestrationRuntimeStatus.Completed
    )

    await dispatch_reanalysis(raw_command(), client, store, dequeue_count=2)

    store.mark_reanalysis_failed.assert_not_called()
    store.release_reanalysis_lock.assert_called_once_with("job-1", "operation-1")
    emitted.assert_not_called()


@pytest.mark.parametrize("metadata_kind", ["valid", "missing", "invalid", "malformed"])
def test_terminal_reanalysis_failure_preserves_interaction_action(
    monkeypatch, metadata_kind
):
    import services.brief_generator as brief_module
    import workflows.activities as activities_module

    emitted = Mock()
    monkeypatch.setattr(brief_module, "emit_feature", emitted)
    store = Mock()
    store.get_job_by_id.return_value = {"id": "job", "status": "completed"}
    monkeypatch.setattr(activities_module.container, "_job_store", store)

    action, operation, job_id, user_id = [str(uuid.uuid4()) for _ in range(4)]
    telemetry_context = None
    if metadata_kind == "valid":
        telemetry_context = {"action_id": action}
    elif metadata_kind == "invalid":
        telemetry_context = {"action_id": "private filename.txt"}
    elif metadata_kind == "malformed":
        telemetry_context = "legacy metadata"

    options = ReanalysisOptions(
        operation_id=operation,
        correlation_id=operation,
        user_id=user_id,
        telemetry_context=telemetry_context,
    )
    report = FailureReport(
        scope=FailureScope.REANALYSIS,
        job_id=job_id,
        generation=operation,
        failure={"code": "temporary", "reason": "Synthetic outcome", "retryable": True},
        reanalysis=options,
    )
    record_pipeline_failure(report.to_dict())

    store.mark_reanalysis_failed.assert_called_once_with(operation, "Synthetic outcome")
    store.release_reanalysis_lock.assert_called_once_with(job_id, operation)
    assert emitted.call_count == 1
    assert emitted.call_args.kwargs["action_id"] == (
        action if metadata_kind == "valid" else operation
    )
    assert emitted.call_args.kwargs["operation_id"] == operation
