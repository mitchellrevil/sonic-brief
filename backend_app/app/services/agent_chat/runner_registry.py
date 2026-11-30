from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable
from typing import Any


MAX_AG_UI_AGENT_RUNNERS = 500


class AgUiAgentRunnerRegistry:
    def __init__(self, *, max_runners: int = MAX_AG_UI_AGENT_RUNNERS) -> None:
        self.max_runners = max_runners
        self._runners: OrderedDict[Hashable, Any] = OrderedDict()
        self._thread_ids: dict[Hashable, str] = {}
        self._approval_aliases: dict[Hashable, OrderedDict[str, tuple[str, str]]] = {}

    def get_runner(self, key: Hashable, agent: Any) -> Any:
        try:
            from agent_framework_ag_ui import AgentFrameworkAgent
        except (ImportError, ModuleNotFoundError) as exc:  # pragma: no cover
            raise RuntimeError("Microsoft Agent Framework AG-UI integration is not installed") from exc

        runner = self._runners.pop(key, None)
        if runner is None:
            runner = AgentFrameworkAgent(agent, require_confirmation=True)
        else:
            runner.agent = agent

        self._runners[key] = runner
        while len(self._runners) > self.max_runners:
            evicted_key, _ = self._runners.popitem(last=False)
            self._thread_ids.pop(evicted_key, None)
            self._approval_aliases.pop(evicted_key, None)
        return runner

    def thread_id_for(self, key: Hashable, default: str) -> str:
        return self._thread_ids.get(key, default)

    def remember_event_thread_id(self, key: Hashable, event: Any) -> None:
        thread_id = getattr(event, "thread_id", None) or getattr(event, "threadId", None)
        if thread_id:
            self._thread_ids[key] = str(thread_id)

    def remember_approval(self, key: Hashable, thread_id: str, event: Any) -> None:
        if getattr(event, "name", None) != "function_approval_request":
            return
        value = getattr(event, "value", None)
        if not isinstance(value, dict):
            return
        call = value.get("functionCall") or value.get("function_call") or {}
        if not isinstance(call, dict):
            return
        call_id = call.get("callId") or call.get("call_id")
        approval_id = value.get("id")
        if not call_id or not approval_id:
            return
        aliases = self._approval_aliases.setdefault(key, OrderedDict())
        aliases[str(approval_id)] = (thread_id, str(call_id))
        while len(aliases) > 256:
            aliases.popitem(last=False)

    def legacy_approval_id(self, key: Hashable, thread_id: str, call_id: str) -> str:
        # Use only server-emitted aliases in this user's runner and thread.
        # Ambiguous/stale IDs remain subject to the SDK's pending-state checks.
        matches = [
            approval_id
            for approval_id, identity in self._approval_aliases.get(key, {}).items()
            if identity == (thread_id, call_id)
        ]
        if len(matches) > 1:
            raise ValueError("Ambiguous legacy approval ID; refresh the conversation")
        return matches[0] if matches else call_id

    def discard(self, key: Hashable) -> None:
        self._runners.pop(key, None)
        self._thread_ids.pop(key, None)
        self._approval_aliases.pop(key, None)

    def clear(self) -> None:
        self._runners.clear()
        self._thread_ids.clear()
        self._approval_aliases.clear()


ag_ui_agent_runners = AgUiAgentRunnerRegistry()

