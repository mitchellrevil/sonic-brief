"""Unified observability and sanitized error boundary for triggers and activities.

Every Azure Function entry point (queue, timer, or Durable activity) uses these
helpers so logs, OpenTelemetry spans, and exception capture stay consistent and
private user data never leaks into Azure Functions host exception messages.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

from core.errors import ClaimLostError
from core.logging import function_invocation_logs
from core.telemetry import capture_exception, diagnostic_event, invocation_context, worker_span


@contextmanager
def observed_invocation(
    function_name: str,
    *,
    span_name: Optional[str] = None,
    context: Any = None,
    telemetry_context: Optional[Dict[str, Any]] = None,
    job_id: Optional[str] = None,
    operation_id: Optional[str] = None,
    public_error_message: str = "Worker invocation failed",
) -> Iterator[None]:
    """Wrap a trigger or activity invocation with logs, spans, and safe errors."""
    with function_invocation_logs(function_name), invocation_context(context):
        if span_name:
            with worker_span(
                span_name,
                telemetry_context if isinstance(telemetry_context, dict) else None,
                job_id=job_id,
                operation_id=operation_id,
            ):
                yield
        else:
            yield


def raise_sanitized_failure(
    exc: BaseException,
    public_message: str,
    *,
    job_id: Optional[str] = None,
    operation_id: Optional[str] = None,
) -> None:
    """Capture redacted telemetry for an unexpected error and raise a safe host error."""
    if isinstance(exc, ClaimLostError):
        diagnostic_event("job.processing.claim_lost")
        raise exc
    capture_exception(exc, job_id=job_id, operation_id=operation_id)
    raise RuntimeError(public_message) from None
