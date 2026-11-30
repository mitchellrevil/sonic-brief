"""Typed pipeline exceptions and user-safe failure classification.

Separates expected cancellations (ClaimLostError) from retryable transient
infrastructure faults (TransientPipelineError) and terminal permanent failures
(PermanentPipelineError) so orchestrators only retry work that can recover.
"""

from __future__ import annotations

from typing import Any, Dict

from azure.cosmos.exceptions import CosmosHttpResponseError

from core.failure_reason import (
    SUBMISSION_UNCONFIRMED,
    explain_failure,
    retry_available,
)

COSMOS_SERVICE_ERRORS = (
    CosmosHttpResponseError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
)


class CosmosServiceError(Exception):
    """Raised when a Cosmos DB persistence operation fails."""


class ClaimLostError(CosmosServiceError):
    """Processing must stop cleanly without failing another owner's job."""

    _sonic_expected_cancellation = True


class CheckpointContentionError(CosmosServiceError):
    """Optimistic concurrency retries were exhausted; caller may safely retry."""


class PipelineError(Exception):
    """Domain error carrying a user-safe, serializable failure payload."""

    def __init__(self, failure: Dict[str, Any], message: str | None = None) -> None:
        self.failure = dict(failure)
        super().__init__(message or self.failure.get("reason") or "Pipeline operation failed")

    @property
    def retryable(self) -> bool:
        return bool(self.failure.get("retryable"))

    @property
    def code(self) -> str:
        return str(self.failure.get("code") or "unknown")


class TransientPipelineError(PipelineError):
    """Retryable infrastructure or provider error (e.g. 429, 503, timeout, 412)."""


class PermanentPipelineError(PipelineError):
    """Non-retryable validation, content, or configuration error."""


def classify_error(exc: BaseException) -> PipelineError:
    """Map any exception to a typed transient or permanent PipelineError."""
    if isinstance(exc, PipelineError):
        return exc
    if isinstance(exc, CheckpointContentionError):
        failure = explain_failure("temporarily unavailable")
        return TransientPipelineError(failure, message=str(exc))
    failure = explain_failure(exc)
    if failure.get("retryable"):
        return TransientPipelineError(failure)
    return PermanentPipelineError(failure)


def is_transient_error(exc: BaseException) -> bool:
    """Return True when retrying the failed operation has a chance of succeeding."""
    if isinstance(exc, ClaimLostError):
        return False
    if isinstance(exc, (TransientPipelineError, CheckpointContentionError)):
        return True
    if isinstance(exc, PermanentPipelineError):
        return False
    return bool(explain_failure(exc).get("retryable"))


__all__ = [
    "COSMOS_SERVICE_ERRORS",
    "CheckpointContentionError",
    "ClaimLostError",
    "CosmosServiceError",
    "PermanentPipelineError",
    "PipelineError",
    "SUBMISSION_UNCONFIRMED",
    "TransientPipelineError",
    "classify_error",
    "explain_failure",
    "is_transient_error",
    "retry_available",
]
