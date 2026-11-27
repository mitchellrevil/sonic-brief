import json
from unittest.mock import AsyncMock, Mock
import uuid

import pytest

from usage import emit_processing_outcome


def test_administrator_recovery_uses_actor_and_operation(monkeypatch):
    from core import telemetry

    emitted = Mock()
    monkeypatch.setattr(telemetry, "emit_feature", emitted)
    actor, operation, owner, job_id = [str(uuid.uuid4()) for _ in range(4)]
    emit_processing_outcome(
        {
            "user_id": owner,
            "telemetry_recovery": {"user_id": actor, "operation_id": operation},
        },
        job_id,
        "succeeded",
    )
    assert emitted.call_args.args == ("reprocessing", "succeeded")
    assert emitted.call_args.kwargs["user_id"] == actor
    assert emitted.call_args.kwargs["operation_id"] == operation
    assert emitted.call_args.kwargs["initiator"] == "administrator_recovery"


@pytest.mark.asyncio
async def test_queue_invocation_failure_does_not_export_private_exception_text(monkeypatch):
    from triggers import processing

    monkeypatch.setattr(
        processing.worker_dependencies, "get_job_records", Mock(return_value=Mock())
    )
    dispatch = AsyncMock(side_effect=ValueError("private.docx?sig=secret"))
    monkeypatch.setattr(processing, "dispatch_upload", dispatch)
    binding = json.dumps({"taskHubName": "test", "creationUrls": {}, "managementUrls": {}})
    handle_message = processing.process_accepted_recording.build().get_user_function()
    with pytest.raises(RuntimeError) as failure:
        await handle_message(message=Mock(), client=binding, context=None)
    dispatch.assert_awaited_once()
    assert str(failure.value) == "Accepted upload processing failed"
    assert failure.value.__suppress_context__


@pytest.mark.parametrize("recovery", [False, True])
@pytest.mark.parametrize("metadata_kind", ["valid", "missing", "invalid", "malformed"])
def test_processing_outcomes_preserve_interaction_action_across_retries(
    monkeypatch, recovery, metadata_kind
):
    from core import telemetry

    emitted = Mock()
    monkeypatch.setattr(telemetry, "emit_feature", emitted)
    action, actor, operation, job_id = [str(uuid.uuid4()) for _ in range(4)]
    job = {"user_id": actor}
    if metadata_kind == "valid":
        job["telemetry_context"] = {"action_id": action}
    elif metadata_kind == "invalid":
        job["telemetry_context"] = {"action_id": "private filename.txt"}
    elif metadata_kind == "malformed":
        job["telemetry_context"] = "legacy metadata"
    if recovery:
        job["telemetry_recovery"] = {"user_id": actor, "operation_id": operation}
    expected_action = action if metadata_kind == "valid" else operation if recovery else job_id
    for stage in ("succeeded", "failed", "failed"):
        emit_processing_outcome(job, job_id, stage)
        assert emitted.call_args.kwargs["action_id"] == expected_action
        assert emitted.call_args.kwargs["job_id"] == job_id
        if recovery:
            assert emitted.call_args.kwargs["operation_id"] == operation
