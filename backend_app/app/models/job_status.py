"""
Canonical job status constants used throughout the application.

These values must be kept in sync with the Az Functions pipeline 
(az-func-audio/core/job_status.py) to ensure SSE streaming works correctly.
"""

from datetime import UTC, datetime
from typing import Any, Set, Literal

# Valid job status values.
JobStatusType = Literal[
    "uploaded",
    "queued",
    "transcribing", 
    "transcribed",
    "analysing",
    "completed",
    "failed",
    "error"
]

# Canonical status values
UPLOADED = "uploaded"
QUEUED = "queued"
TRANSCRIBING = "transcribing"
TRANSCRIBED = "transcribed"
ANALYSING = "analysing"
COMPLETED = "completed"
FAILED = "failed"
ERROR = "error"

# Status sets
VALID_STATUSES: Set[str] = {
    UPLOADED,
    QUEUED,
    TRANSCRIBING,
    TRANSCRIBED,
    ANALYSING,
    COMPLETED,
    FAILED,
    ERROR,
}

TERMINAL_STATUSES: Set[str] = {
    COMPLETED,
    FAILED,
    ERROR,
}

IN_PROGRESS_STATUSES: Set[str] = {
    TRANSCRIBING,
    TRANSCRIBED,
    ANALYSING,
}


def has_live_processing_claim(job: dict[str, Any]) -> bool:
    claim = job.get("processing_claim")
    if not isinstance(claim, dict):
        return False
    expires_at = claim.get("expires_at")
    if not isinstance(expires_at, str):
        return False
    try:
        expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    return expiry > datetime.now(UTC)

# Files filters group persisted lifecycle states without changing stored statuses.
LIST_STATUS_GROUPS = {
    "queued": (QUEUED, UPLOADED),
    "uploaded": (QUEUED, UPLOADED),
    "processing": ("processing", "pending", TRANSCRIBING, TRANSCRIBED, ANALYSING),
    "failed": (FAILED, ERROR),
}


def is_valid_status(status: str) -> bool:
    """Check if a status value is in the canonical set."""
    return status in VALID_STATUSES


def is_terminal_status(status: str) -> bool:
    """Check if a status indicates the job is done processing."""
    return status in TERMINAL_STATUSES


def is_in_progress_status(status: str) -> bool:
    """Check if a status indicates active processing."""
    return status in IN_PROGRESS_STATUSES
