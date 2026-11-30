from typing import Any, Mapping
from .models import MeetingTemplateWorkflowResult
from .workflow import run_meeting_template_workflow, run_meeting_template_workflow_sync

__all__ = [
    "MeetingTemplateWorkflowResult",
    "run_meeting_template_workflow",
    "run_meeting_template_workflow_sync",
    "should_use_template_agent_workflow",
]


def should_use_template_agent_workflow(
    prompt_metadata: Mapping[str, Any] | None,
) -> bool:
    return bool(
        prompt_metadata
        and prompt_metadata.get("analysis_workflow", "standard") == "structured_review"
    )
