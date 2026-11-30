from __future__ import annotations

import logging
import sys

import structlog
from structlog.typing import Processor


def export_diagnostic(logger, method, event):
    from .telemetry import capture_exception, diagnostic_event

    exc_info = event.get("exc_info")
    if exc_info:
        exception = exc_info[1] if isinstance(exc_info, tuple) else sys.exc_info()[1]
        if exception:
            capture_exception(
                exception,
                **{key: value for key, value in event.items() if key != "exc_info"},
            )
    elif method in {"warning", "error", "critical"}:
        diagnostic_event(
            str(event.get("event", "application.error")),
            **{key: value for key, value in event.items() if key != "event"},
        )
    return event


def redact_log(logger, method, event):
    from .telemetry import approved_attributes, exception_details, safe_path

    safe = approved_attributes(event)
    safe["event"] = str(event.get("event", "application.log")).split(" ", 1)[0]
    for key in ("level", "timestamp", "duration_ms", "status_code", "count", "method"):
        if key in event:
            safe[key] = event[key]
    if "path" in event:
        safe["path"] = safe_path(str(event["path"]))
    exc_info = event.get("exc_info")
    exception = (
        exc_info[1]
        if isinstance(exc_info, tuple)
        else sys.exc_info()[1]
        if exc_info
        else None
    )
    if exception:
        safe.update(exception_details(exception))
    return safe


def configure_logging(
    log_level: str = "INFO", *, environment: str = "development"
) -> None:
    level = getattr(logging, log_level.upper(), logging.INFO)
    is_local = environment.lower() in {"local", "development", "dev", "test"}

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.StackInfoRenderer(),
        structlog.dev.set_exc_info,
        export_diagnostic,
        redact_log,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    renderer: Processor
    if is_local:
        renderer = structlog.dev.ConsoleRenderer(colors=False)
    else:
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )

    logging.basicConfig(
        format="%(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
        level=level,
        force=True,
    )
    from .telemetry import RedactedConsoleFilter

    for handler in logging.getLogger().handlers:
        handler.addFilter(RedactedConsoleFilter())
    for noisy_logger in (
        "azure",
        "azure.cosmos",
        "azure.identity",
        "azure.core",
        "urllib3",
        "httpx",
        "httpcore",
    ):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)


get_logger = structlog.get_logger
