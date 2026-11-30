from types import SimpleNamespace

import pytest

from app.services.agent_chat.runner_registry import AgUiAgentRunnerRegistry


def test_registry_remembers_adapter_thread_id():
    registry = AgUiAgentRunnerRegistry()
    key = ("job-analysis", "job-1")

    assert registry.thread_id_for(key, "job-1") == "job-1"

    registry.remember_event_thread_id(key, SimpleNamespace(thread_id="response-thread-1"))

    assert registry.thread_id_for(key, "job-1") == "response-thread-1"


def test_legacy_approval_alias_is_scoped_and_ambiguous_calls_are_rejected():
    registry = AgUiAgentRunnerRegistry()
    key = ("job-analysis", "user-1", "job-1")
    event = SimpleNamespace(
        name="function_approval_request",
        value={"id": "occurrence-1", "functionCall": {"callId": "call-1"}},
    )
    registry.remember_approval(key, "thread-1", event)

    assert registry.legacy_approval_id(key, "thread-1", "call-1") == "occurrence-1"
    assert registry.legacy_approval_id(key, "other-thread", "call-1") == "call-1"
    assert registry.legacy_approval_id(("job-analysis", "user-2", "job-1"), "thread-1", "call-1") == "call-1"

    event.value["id"] = "occurrence-2"
    registry.remember_approval(key, "thread-1", event)
    with pytest.raises(ValueError, match="Ambiguous legacy approval"):
        registry.legacy_approval_id(key, "thread-1", "call-1")

    registry.discard(key)
    assert registry.legacy_approval_id(key, "thread-1", "call-1") == "call-1"
