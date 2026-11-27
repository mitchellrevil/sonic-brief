from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ...repositories.chat_approvals import ChatApprovalRepository


class DurableJobApprovals:
    """Persist SDK-issued authority and atomically consume it before SDK execution.

    Only the SDK's local apply_patch owner is supported. No authority is recovered
    from client messages or shared state. A claim is never released for retry:
    interruption after claiming cannot prove that the blob write did not happen.
    """

    def __init__(
        self,
        repository: ChatApprovalRepository,
        *,
        user: dict[str, Any],
        job_id: str,
        thread_id: str,
    ):
        self.repository = repository
        self.thread_id = thread_id
        self.job_id = job_id
        identity = [user.get("microsoft_tid") or "", user.get("id"), job_id, thread_id]
        if not user.get("id"):
            raise ValueError("An authenticated identity is required")
        self.scope = hashlib.sha256(
            json.dumps(identity, separators=(",", ":")).encode()
        ).hexdigest()
        self.claimed: dict[str, Any] | None = None
        self.accepted: bool | None = None

    async def claim(self, resume: Any) -> dict[str, Any]:
        if not isinstance(resume, dict) or set(resume) - {"id", "value"}:
            raise ValueError("Approval must contain one decision")
        approval_id, decision = resume.get("id"), resume.get("value")
        if not isinstance(approval_id, str) or not approval_id:
            raise ValueError("Approval ID is required")
        if not isinstance(decision, dict) or set(decision) != {"accepted"}:
            raise ValueError(
                "Approval arguments cannot be changed; request a new patch"
            )
        if not isinstance(decision["accepted"], bool):
            raise ValueError("Approval decision must be a boolean")
        self.claimed = await self.repository.claim(self.scope, approval_id)
        self.accepted = decision["accepted"]
        return self.claimed

    @staticmethod
    def _sdk_store(runner: Any) -> Any:
        # Pinned ag-ui 1.6 has no public constructor argument for this store.
        # Keep this narrow adapter covered by tests against the pinned SDK.
        store = getattr(runner, "_approval_state_store", None)
        if store is None:
            raise RuntimeError("Installed AG-UI SDK does not support approval recovery")
        return store

    async def stream(
        self,
        *,
        agent: Any,
        messages: Sequence[dict[str, Any]],
        source_version: dict[str, str] | None,
        run_id: str | None = None,
        state: dict[str, Any] | None = None,
    ) -> AsyncIterator[Any]:
        from agent_framework_ag_ui import AgentFrameworkAgent
        from agent_framework_ag_ui._approval_lifecycle import ApprovalExecutionOwner
        from agent_framework_ag_ui._approval_state import approval_state_thread_id

        # Each request owns its runner. The database claim, rather than a worker's
        # registry or an in-process lock, decides who may resume an approval.
        runner = AgentFrameworkAgent(agent, require_confirmation=True)
        store = self._sdk_store(runner)
        thread_key = approval_state_thread_id(
            scope=self.scope, thread_id=self.thread_id
        )
        input_data: dict[str, Any] = {
            "thread_id": self.thread_id,
            "messages": list(messages),
            "__ag_ui_approval_scope": self.scope,
        }
        if run_id:
            input_data["run_id"] = run_id
        if state:
            input_data["state"] = state
        if self.claimed is not None:
            occurrence = self.claimed["occurrence"]
            arguments = occurrence["arguments"]
            if (
                occurrence["name"] != "apply_patch"
                or hashlib.sha256(arguments.encode()).hexdigest()
                != self.claimed["arguments_digest"]
            ):
                raise ValueError("Stored approval is invalid; request a new patch")
            store.register(
                thread_ids=[thread_key],
                owner=ApprovalExecutionOwner.LOCAL,
                scope=self.scope,
                **occurrence,
            )
            input_data["resume"] = {
                "id": self.claimed["approval_id"],
                "value": {"accepted": self.accepted},
            }

        finished = failed = False
        try:
            async for event in runner.run(input_data):
                if getattr(event, "name", None) == "function_approval_request":
                    value = event.value
                    approval_id = str(value["id"])
                    occurrence = store.lifecycle.pending_occurrence(
                        thread_id=thread_key,
                        interrupt_id=approval_id,
                    )
                    if (
                        occurrence is None
                        or occurrence.name != "apply_patch"
                        or occurrence.owner is not ApprovalExecutionOwner.LOCAL
                        or not source_version
                    ):
                        raise ValueError(
                            "Cannot persist this patch approval; refresh the analysis"
                        )
                    await self.repository.create(
                        self.scope,
                        {
                            "approval_id": approval_id,
                            "job_id": self.job_id,
                            "source_version": source_version,
                            "arguments_digest": hashlib.sha256(
                                occurrence.arguments.encode()
                            ).hexdigest(),
                            "occurrence": {
                                "name": occurrence.name,
                                "arguments": occurrence.arguments,
                                "request_id": occurrence.response_id,
                                "interrupt_id": occurrence.active_interrupt_id,
                                "call_id": occurrence.identity.call_id,
                                "function_call_id": occurrence.function_call_id,
                            },
                        },
                    )
                event_type = str(getattr(event, "type", ""))
                finished |= "RUN_FINISHED" in event_type
                failed |= "RUN_ERROR" in event_type
                yield event
        finally:
            if self.claimed is not None:
                status = "indeterminate"
                if finished and not failed:
                    status = "completed" if self.accepted else "rejected"
                await self.repository.finish(self.claimed, status)
