"""Centralized retry policies, polling backoff, and optimistic-concurrency loop."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Callable, Optional, Tuple, TypeVar

try:
    import azure.durable_functions as df
except ImportError:  # pragma: no cover - allows non-Durable unit tests without durable pkg
    df = None

from core.errors import CheckpointContentionError

T = TypeVar("T")

# Progressive Speech polling cadence (seconds): fast early feedback, gentle long tail.
POLL_BACKOFF_SECONDS = (10, 15, 30, 30, 60)

# Reset Durable sub-orchestrator history after this many polls via continue_as_new.
POLL_CONTINUE_AS_NEW_THRESHOLD = 20

# Default optimistic-concurrency attempts for Cosmos DB ETag conditional writes.
DEFAULT_ETAG_RETRY_ATTEMPTS = 8


def build_retry_options(
    *,
    first_retry_interval_ms: int,
    max_attempts: int,
) -> Any:
    """Create a Durable RetryOptions instance."""
    if df is None:
        return None
    return df.RetryOptions(
        first_retry_interval_in_milliseconds=first_retry_interval_ms,
        max_number_of_attempts=max_attempts,
    )


# Cosmos DB / Blob Storage checkpoint activities.
PERSISTENCE_RETRY = build_retry_options(
    first_retry_interval_ms=2_000,
    max_attempts=3,
)

# Speech submission & polling step (tolerates transient storage/Cosmos/Speech blips).
SPEECH_RETRY = build_retry_options(
    first_retry_interval_ms=3_000,
    max_attempts=3,
)

# LLM condensation & brief-generation steps (absorbs transient 429/502/503/timeouts).
MODEL_RETRY = build_retry_options(
    first_retry_interval_ms=5_000,
    max_attempts=3,
)


def poll_delay_for_attempt(attempt: int) -> timedelta:
    """Return the progressive delay before the next Speech status check."""
    index = min(max(attempt, 0), len(POLL_BACKOFF_SECONDS) - 1)
    return timedelta(seconds=POLL_BACKOFF_SECONDS[index])


def run_with_etag_retry(
    attempt_fn: Callable[[], Tuple[bool, Optional[T]]],
    *,
    max_attempts: int = DEFAULT_ETAG_RETRY_ATTEMPTS,
    exhausted_message: str = "Record changed too frequently to save update",
    error_factory: Callable[[str], Exception] = CheckpointContentionError,
) -> T:
    """Run an optimistic-concurrency attempt until it succeeds or retries exhaust.

    `attempt_fn` must return `(True, value)` when committed (or no-op) and
    `(False, None)` when an HTTP 412 ETag precondition conflict asks for a reload.
    """
    for _ in range(max_attempts):
        committed, result = attempt_fn()
        if committed:
            return result
    raise error_factory(exhausted_message)
