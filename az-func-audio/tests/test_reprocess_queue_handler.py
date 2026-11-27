import json
import uuid
from unittest.mock import Mock

import pytest

from jobs.rerun_delivery import ReprocessCommand, AnalysisRerunDelivery
from jobs.rerun_analysis import ReprocessResponse


def command() -> ReprocessCommand:
    return ReprocessCommand.from_message_body(
        json.dumps(
            {
                "operation_id": "operation-1",
                "correlation_id": "correlation-1",
                "job_id": "job-1",
            }
        ).encode("utf-8")
    )


def operation_store() -> Mock:
    store = Mock()
    store.claim.return_value = {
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
        if function.get_function_name() == "ReprocessAnalysisQueue"
    )
    queue_trigger = next(
        binding
        for binding in reprocess_function.get_bindings()
        if binding.type == "queueTrigger"
    )

    assert queue_trigger.queue_name == "analysis-reprocess"


def test_command_validation_happens_at_the_queue_boundary():
    with pytest.raises(ValueError, match="valid JSON"):
        ReprocessCommand.from_message_body(b"not-json")
    with pytest.raises(ValueError, match="operation_id"):
        ReprocessCommand.from_message_body(b'{"job_id":"job-1"}')


def test_success_records_output_and_releases_the_job_lock():
    store = operation_store()
    service = Mock()
    service.reprocess.return_value = ReprocessResponse(
        {"status": "success", "job_id": "output-1", "attempt_number": 3},
        200,
    )
    handler = AnalysisRerunDelivery(store, service)

    handler.process(command(), dequeue_count=1)

    store.mark_succeeded.assert_called_once_with(
        "operation-1",
        output_job_id="output-1",
        analysis_attempt_number=3,
    )
    store.release_lock.assert_called_once_with("job-1", "operation-1")


def test_duplicate_delivery_is_skipped_before_analysis():
    store = operation_store()
    store.claim.return_value = None
    service = Mock()
    handler = AnalysisRerunDelivery(store, service)

    handler.process(command(), dequeue_count=1)

    service.reprocess.assert_not_called()


def test_transient_failure_is_recorded_and_raised_for_queue_retry():
    store = operation_store()
    service = Mock()
    service.reprocess.return_value = ReprocessResponse(
        {"status": "error", "message": "OpenAI unavailable"},
        500,
    )
    handler = AnalysisRerunDelivery(store, service)

    with pytest.raises(RuntimeError, match="OpenAI unavailable"):
        handler.process(command(), dequeue_count=1)

    store.mark_retrying.assert_called_once_with(
        "operation-1",
        "OpenAI unavailable",
    )
    store.release_lock.assert_not_called()


def test_final_failure_is_terminal_and_releases_the_job_lock():
    store = operation_store()
    service = Mock()
    service.reprocess.side_effect = RuntimeError("persistent failure")
    handler = AnalysisRerunDelivery(store, service)

    with pytest.raises(RuntimeError, match="persistent failure"):
        handler.process(command(), dequeue_count=5)

    store.mark_failed.assert_called_once_with("operation-1", "persistent failure")
    store.release_lock.assert_called_once_with("job-1", "operation-1")


def test_invalid_job_request_fails_without_retrying():
    store = operation_store()
    service = Mock()
    service.reprocess.return_value = ReprocessResponse(
        {"status": "error", "message": "Job not found"},
        404,
    )
    handler = AnalysisRerunDelivery(store, service)

    handler.process(command(), dequeue_count=1)

    store.mark_failed.assert_called_once_with("operation-1", "Job not found")
    store.mark_retrying.assert_not_called()
    store.release_lock.assert_called_once_with("job-1", "operation-1")


@pytest.mark.parametrize("metadata_kind", ["valid", "missing", "invalid", "malformed"])
@pytest.mark.parametrize("status_code", [200, 404, 500])
def test_terminal_queue_outcomes_keep_the_original_interaction_action(
    monkeypatch, metadata_kind, status_code
):
    import jobs.rerun_delivery as module

    emitted = Mock()
    monkeypatch.setattr(module, "emit_feature", emitted)
    action, operation, job_id = [str(uuid.uuid4()) for _ in range(3)]
    payload = {"job_id": job_id, "user_id": str(uuid.uuid4())}
    if metadata_kind == "valid":
        payload["telemetry_context"] = {"action_id": action}
    elif metadata_kind == "invalid":
        payload["telemetry_context"] = {"action_id": "private filename.txt"}
    elif metadata_kind == "malformed":
        payload["telemetry_context"] = "legacy metadata"
    queued = ReprocessCommand(operation, operation, payload)
    store = operation_store()
    store.claim.return_value = {"job_id": job_id}
    service = Mock()
    service.reprocess.return_value = ReprocessResponse(
        {"job_id": job_id, "message": "Synthetic outcome"}, status_code
    )
    handler = AnalysisRerunDelivery(store, service)
    if status_code == 500:
        with pytest.raises(RuntimeError):
            handler.process(queued, dequeue_count=2)
    else:
        handler.process(queued, dequeue_count=1)
    assert emitted.call_count == 1
    assert emitted.call_args.kwargs["action_id"] == (
        action if metadata_kind == "valid" else operation
    )
    assert emitted.call_args.kwargs["operation_id"] == operation
