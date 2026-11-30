"""Process-owned, bounded Azure Monitor transport; never export on a request thread.

The worker ships the same module because API and Functions deploy independently.
Tests enforce parity. Only this module owns worker SDK exporters; the Functions
host owns invocation telemetry and does not receive application log records.
"""

from __future__ import annotations

import logging
import hashlib
import atexit
import os
import queue
import re
import threading
import time
import traceback
import uuid
import inspect
from functools import wraps
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from urllib.parse import urlsplit

from opentelemetry import metrics, propagate, trace
from opentelemetry.instrumentation.utils import suppress_instrumentation
from opentelemetry._logs import set_logger_provider
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler, LogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics import AlwaysOffExemplarFilter
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

EVENT_NAME = "sonic.feature_usage.v1"
FEATURES = frozenset(
    {
        "recording_normal",
        "recording_hybrid",
        "system_audio",
        "voice_isolation",
        "submission",
        "processing",
        "analysis_edit",
        "speaker_edit",
        "reprocessing",
        "analysis_chat",
        "chat_patch",
        "analysis_open",
        "transcript_open",
        "analysis_copy",
        "transcript_copy",
        "analysis_download",
        "transcript_download",
        "sharing_create",
        "sharing_remove",
        "draft_resume",
        "offline_queue",
        "offline_sync",
        "teams_import",
        "pwa_install",
        "template_suggestion",
    }
)
STAGES = frozenset({"exposed", "attempted", "succeeded", "failed", "cancelled"})
# Aggregate metrics must not accumulate series for URLs, user identifiers or
# arbitrary instrumentor attributes. Routes/dependencies remain in full traces.
METRIC_DIMENSIONS = frozenset(
    {
        "http.method",
        "http.request.method",
        "http.status_code",
        "http.response.status_code",
        "signal",
    }
)
IDENTIFIERS = frozenset(
    {
        "user_id",
        "job_id",
        "operation_id",
        "action_id",
        "event_id",
        "template_id",
        "request_id",
        "invocation_id",
    }
)
CHAT_FAILURE_CODES = frozenset({
    "APPROVAL_RESUME_NOT_FOUND",
    "APPROVAL_RESUME_INVALID",
    "APPROVAL_RESUME_CANCELLED",
    "APPROVAL_INVOCATION_DISABLED",
    "RateLimitError",
    "APITimeoutError",
    "APIConnectionError",
    "TimeoutError",
    "rate_limit_exceeded",
    "context_length_exceeded",
    "content_filter",
    "CHAT_RUN_ERROR_UNSPECIFIED",
})
DIMENSIONS = {
    "error_code": CHAT_FAILURE_CODES,
    "availability": {"available", "unavailable"},
    "source": {"recording", "upload", "teams"},
    "initiator": {"user", "administrator_recovery"},
    "milestone": {
        "requested",
        "selected",
        "started",
        "completed",
        "queued",
        "accepted",
        "saved",
        "offered",
        "approved",
        "rejected",
        "applied",
        "initiated",
        "resumed",
        "captured",
    },
}
_action_id: ContextVar[str | None] = ContextVar("activity_action_id", default=None)
_request_id: ContextVar[str | None] = ContextVar("telemetry_request_id", default=None)
_invocation: ContextVar[dict | None] = ContextVar("telemetry_invocation", default=None)
_processors: list[BoundedExport] = []
_initialized = False
_adoption_enabled = False
_diagnostics_enabled = False
_metric_reader = None
_emission_errors = 0
_event_logger = logging.getLogger("sonic.activity")
_diagnostic_logger = logging.getLogger("sonic.diagnostics")
_safe_segments = frozenset(
    "api v1 jobs upload uploads complete auth me refresh logout analytics system adoption activity users templates prompts stream chat analysis transcript transcription speakers reprocess operations sharing health live ready files status categories suggestions recording consent".split()
)


def enabled(name: str) -> bool:
    return os.getenv(name, "false").lower() in {"1", "true", "yes"}


def opaque_id(value: object) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def opaque_user_id(value: object) -> str | None:
    identifier = opaque_id(value)
    if identifier:
        return identifier
    if isinstance(value, str) and re.fullmatch(r"user_[0-9]{13}", value):
        return value
    # AuthIdentityService persists Entra identities in this canonical opaque
    # format. User IDs retain it so reporting can resolve canonical dimensions.
    uuid_segment = (
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    )
    if isinstance(value, str) and re.fullmatch(
        rf"entra_{uuid_segment}_{uuid_segment}", value, flags=re.IGNORECASE
    ):
        return value
    return None


def opaque_template_id(value: object) -> str | None:
    identifier = opaque_id(value)
    if identifier:
        return identifier
    if isinstance(value, str) and re.fullmatch(
        r"subcategory_[0-9]{13}(?:_[0-9a-fA-F]{32})?", value
    ):
        return value
    if isinstance(value, str) and re.fullmatch(r"template_sha256_[0-9a-f]{64}", value):
        return value
    # Older templates embedded descriptive text in their IDs. Export only a
    # stable opaque reference; the collector resolves it against canonical data.
    if (
        isinstance(value, str)
        and len(value) <= 512
        and re.fullmatch(r"subcategory_[0-9]{13}_.+", value)
    ):
        return "template_sha256_" + hashlib.sha256(value.encode("utf-8")).hexdigest()
    return None


def safe_path(path: str) -> str:
    return "/".join(
        segment if segment in _safe_segments or not segment else "[id]"
        for segment in path.split("/")
    )


def safe_span_name(span) -> str:
    attributes = span.attributes or {}
    route = attributes.get("http.route")
    method = attributes.get("http.request.method") or attributes.get("http.method")
    if route and method:
        return f"{method} {safe_path(str(route))}"
    if span.name in {
        "GET",
        "POST",
        "PUT",
        "DELETE",
        "PATCH",
        "HEAD",
        "OPTIONS",
        "processing.process",
        "processing.transcription",
        "processing.analysis",
        "activity.import",
        "reprocessing.process",
        "chat.response",
    }:
        return span.name
    return str(method or "dependency")


def safe_url(value: object) -> str:
    parsed = urlsplit(str(value))
    # Dependency resource names and SAS/query parameters can contain user data.
    return f"{parsed.scheme}://{parsed.hostname or ''}/[resource]"


def exception_details(exc: BaseException) -> dict[str, str]:
    frames = (
        traceback.extract_tb(exc.__traceback__)
        if exc.__traceback__
        else traceback.extract_stack()[:-1]
    )
    stack = "\n".join(
        f'File "{os.path.basename(frame.filename)}", line {frame.lineno}, in {frame.name}'
        for frame in frames
    )
    return {
        "exception.type": type(exc).__name__,
        "exception.message": type(exc).__name__,
        "exception.stacktrace": stack,
    }


def chat_run_failure_code(code: object) -> str:
    """Keep explicit known SDK codes without inspecting provider/user text."""
    if isinstance(code, str) and code in CHAT_FAILURE_CODES:
        return code
    return "CHAT_RUN_ERROR_UNSPECIFIED"


class RedactedConsoleFilter(logging.Filter):
    """Protect host-collected stdlib logs which bypass our SDK processors."""

    def filter(self, record):
        record.msg = f"{record.name} {record.levelname}"
        record.args = ()
        if record.exc_info and record.exc_info[1]:
            details = exception_details(record.exc_info[1])
            record.msg += (
                f" {details['exception.type']}\n{details['exception.stacktrace']}"
            )
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True


def approved_attributes(attributes: dict) -> dict:
    safe = {}
    for key, value in attributes.items():
        if key in IDENTIFIERS:
            if key == "user_id":
                identifier = opaque_user_id(value)
            elif key == "template_id":
                identifier = opaque_template_id(value)
            else:
                identifier = opaque_id(value)
            if identifier:
                safe[key] = identifier
        elif key in DIMENSIONS and isinstance(value, str) and value in DIMENSIONS[key]:
            safe[key] = value
        elif key in {
            "schema_version",
            "feature",
            "stage",
            "timestamp",
            "microsoft.custom_event.name",
        }:
            safe[key] = value
        elif key in {
            "http.method",
            "http.request.method",
            "http.status_code",
            "http.response.status_code",
            "network.protocol.version",
            "server.port",
            "db.system",
            "db.system.name",
            "rpc.system",
            "error.type",
        }:
            safe[key] = value
        elif key in {"http.url", "url.full", "url.original"}:
            safe[key] = safe_url(value)
        elif key in {"http.route", "url.path", "http.target"}:
            safe[key] = safe_path(str(value).split("?", 1)[0])
        elif key in {"net.peer.name", "server.address"}:
            safe[key] = (
                str(value).split("?", 1)[0]
                if re.fullmatch(r"[a-zA-Z0-9.:-]+", str(value))
                else "[redacted]"
            )
        elif key == "exception.type":
            safe[key] = str(value).split(":", 1)[0][:100]
        elif key == "exception.message":
            safe[key] = str(attributes.get("exception.type", "ApplicationError")).split(
                ":", 1
            )[0][:100]
        elif key == "exception.stacktrace":
            # Preserve location and exception class, excluding source lines/messages.
            frames = []
            for line in str(value).splitlines():
                frame = re.search(r'File "([^"]+)", line (\d+), in ([\w.<>]+)', line)
                if frame:
                    frames.append(
                        f'File "{os.path.basename(frame[1])}", line {frame[2]}, in {frame[3]}'
                    )
            safe[key] = "\n".join(frames)
    return safe


class BoundedExport(SpanProcessor, LogRecordProcessor):
    """SDK processor with one finite queue and one daemon exporter per signal."""

    def __init__(
        self,
        exporter,
        signal: str,
        capacity: int = 512,
        batch_delay: float = 5.0,
        max_batch_size: int = 64,
    ):
        self.exporter = exporter
        self.signal = signal
        self.queue = queue.Queue(maxsize=capacity)
        self.dropped = 0
        self.errors = 0
        self._batch_delay = batch_delay
        self._max_batch_size = max_batch_size
        self._flush_requested = threading.Event()
        self._stopped = threading.Event()
        self._thread = threading.Thread(
            target=self._drain, name=f"sonic-{signal}-export", daemon=True
        )
        self._thread.start()

    def on_start(self, span, parent_context=None):
        pass

    def on_end(self, span):
        try:
            self._snapshot_span(span)
        except Exception:
            # SDK hooks execute on the business thread; even a malformed span
            # or instrumentor failure must not alter its response or outcome.
            self.errors += 1

    def _snapshot_span(self, span):
        if not _diagnostics_enabled:
            return
        # ReadableSpan is immutable at this boundary; rebuild the export snapshot.
        from opentelemetry.sdk.trace import ReadableSpan
        from opentelemetry.trace import Status
        from opentelemetry.sdk.trace import Event

        clean = ReadableSpan(
            name=safe_span_name(span),
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            kind=span.kind,
            attributes=approved_attributes(dict(span.attributes or {})),
            events=[
                Event(
                    event.name if event.name == "exception" else "stage",
                    attributes=approved_attributes(dict(event.attributes or {})),
                    timestamp=event.timestamp,
                )
                for event in span.events
                if not (
                    event.name == "exception"
                    and (span.attributes or {}).get("sonic.exception.manually_reported")
                    and not (event.attributes or {}).get("sonic.exception.manual")
                )
            ],
            links=[
                trace.Link(
                    link.context, approved_attributes(dict(link.attributes or {}))
                )
                for link in span.links
            ],
            status=Status(span.status.status_code),
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )
        self._offer(clean)

    def on_emit(self, record):
        attrs = dict(record.log_record.attributes or {})
        is_feature = attrs.get("microsoft.custom_event.name") == EVENT_NAME
        if not is_feature and not _diagnostics_enabled:
            return
        record.log_record.attributes = approved_attributes(attrs)
        if not is_feature:
            record.log_record.body = str(record.log_record.body).split(" ", 1)[0][:120]
        self._offer(record)

    def _offer(self, record):
        if self._stopped.is_set():
            self.dropped += 1
            return
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            self.dropped += 1

    def _drain(self):
        while not self._stopped.is_set() or not self.queue.empty():
            try:
                first_record = self.queue.get(timeout=0.1)
            except queue.Empty:
                continue
            batch = self._collect_batch(first_record)
            self._export_batch(batch)

    def _collect_batch(self, first_record):
        batch = [first_record]
        deadline = time.monotonic() + self._batch_delay
        while len(batch) < self._max_batch_size:
            try:
                batch.append(self.queue.get_nowait())
            except queue.Empty:
                remaining_seconds = deadline - time.monotonic()
                if (
                    remaining_seconds <= 0
                    or self._stopped.is_set()
                    or self._flush_requested.is_set()
                ):
                    break
                try:
                    batch.append(self.queue.get(timeout=min(remaining_seconds, 0.1)))
                except queue.Empty:
                    continue
        return batch

    def _export_batch(self, batch):
        try:
            # Exporter HTTP calls must not create dependencies that export themselves.
            with suppress_instrumentation():
                result = self.exporter.export(batch)
            if getattr(result, "name", "") != "SUCCESS":
                self.errors += len(batch)
        except Exception:
            # Exporter outages must not change request/worker outcomes.
            self.errors += len(batch)
        finally:
            for _ in batch:
                self.queue.task_done()

    def force_flush(self, timeout_millis=1000):
        deadline = time.monotonic() + timeout_millis / 1000
        self._flush_requested.set()
        try:
            while self.queue.unfinished_tasks and time.monotonic() < deadline:
                time.sleep(0.01)
            return not self.queue.unfinished_tasks
        finally:
            self._flush_requested.clear()

    def shutdown(self):
        self._stopped.set()
        self._thread.join(timeout=1)


def initialize_telemetry(role: str) -> None:
    global _initialized, _adoption_enabled, _diagnostics_enabled, _metric_reader
    if _initialized:
        return
    _initialized = True
    _adoption_enabled = enabled("SONIC_ADOPTION_ENABLED")
    _diagnostics_enabled = enabled("SONIC_DIAGNOSTICS_ENABLED")
    connection_string = os.getenv("SONIC_MONITOR_CONNECTION_STRING") or os.getenv(
        "APPLICATIONINSIGHTS_CONNECTION_STRING"
    )
    if not connection_string or not (_adoption_enabled or _diagnostics_enabled):
        if not connection_string:
            _adoption_enabled = False
            _diagnostics_enabled = False
        return
    try:
        # SDK statistics create additional providers/export threads outside our
        # buffers. Sonic owns transport-health counters and exporter shutdown.
        os.environ.setdefault("APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL", "true")
        os.environ.setdefault("APPLICATIONINSIGHTS_SDKSTATS_DISABLED", "true")
        from azure.monitor.opentelemetry.exporter import (
            AzureMonitorLogExporter,
            AzureMonitorTraceExporter,
            AzureMonitorMetricExporter,
        )

        resource = Resource(
            {
                "service.name": role,
                "service.instance.id": str(uuid.uuid4()),
                "service.version": os.getenv("SONIC_RELEASE", "local"),
                "deployment.environment.name": os.getenv("ENVIRONMENT", "development"),
            }
        )
        options = dict(
            connection_string=connection_string,
            disable_offline_storage=True,
            timeout=2,
            read_timeout=2,
            retry_total=0,
        )
        log_processor = BoundedExport(AzureMonitorLogExporter(**options), "logs")
        logs = LoggerProvider(resource=resource, shutdown_on_exit=False)
        logs.add_log_record_processor(log_processor)
        set_logger_provider(logs)
        handler = LoggingHandler(logger_provider=logs, level=logging.INFO)
        for logger in (_event_logger, _diagnostic_logger):
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)
            logger.propagate = False
        traces = TracerProvider(
            resource=resource, sampler=ALWAYS_ON, shutdown_on_exit=False
        )
        # Limit Python model/JSON serialization bursts competing with API work
        # for the GIL. Traces keep the same bounded queue and full sampling.
        span_processor = BoundedExport(
            AzureMonitorTraceExporter(**options), "traces", max_batch_size=16
        )
        traces.add_span_processor(span_processor)
        trace.set_tracer_provider(traces)
        _processors.extend([log_processor, span_processor])
        atexit.register(shutdown_telemetry)
        reader = PeriodicExportingMetricReader(
            AzureMonitorMetricExporter(**options),
            export_interval_millis=60000,
            export_timeout_millis=3000,
        )
        _metric_reader = reader
        metrics.set_meter_provider(
            MeterProvider(
                resource=resource,
                metric_readers=[reader],
                views=[View(instrument_name="*", attribute_keys=METRIC_DIMENSIONS)],
                # Exemplars can retain attributes removed by a View. Request
                # trace correlation already has its own complete transport.
                exemplar_filter=AlwaysOffExemplarFilter(),
                shutdown_on_exit=False,
            )
        )
        from opentelemetry.metrics import Observation

        meter = metrics.get_meter("sonic.telemetry")
        meter.create_observable_counter(
            "sonic.telemetry.dropped",
            callbacks=[
                lambda _: [
                    Observation(p.dropped, {"signal": p.signal}) for p in _processors
                ]
            ],
        )
        meter.create_observable_counter(
            "sonic.telemetry.export_errors",
            callbacks=[
                lambda _: [
                    Observation(p.errors, {"signal": p.signal}) for p in _processors
                ]
            ],
        )
        meter.create_observable_counter(
            "sonic.telemetry.emission_errors",
            callbacks=[lambda _: [Observation(_emission_errors)]],
        )
        if _diagnostics_enabled:
            from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
            from opentelemetry.instrumentation.aiohttp_client import (
                AioHttpClientInstrumentor,
            )
            from opentelemetry.instrumentation.requests import RequestsInstrumentor

            HTTPXClientInstrumentor().instrument()
            AioHttpClientInstrumentor().instrument()
            RequestsInstrumentor().instrument()
    except Exception:
        _adoption_enabled = False
        _diagnostics_enabled = False
        logging.getLogger(__name__).warning(
            "telemetry.initialization_failed", exc_info=True
        )


def instrument_api(app) -> None:
    from fastapi.routing import iter_route_contexts

    global _safe_segments
    # Registered static route segments are application code, rather than user
    # input. Preserve endpoint names while redacting every dynamic identifier.
    _safe_segments = _safe_segments | {
        segment
        for route in iter_route_contexts(app.routes)
        for segment in (route.path or "").split("/")
        if re.fullmatch(r"[a-zA-Z0-9_-]+", segment)
    }
    if _diagnostics_enabled:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(
            app,
            excluded_urls=".*/health(/live|/ready)?/?$",
            exclude_spans=["receive", "send"],
        )


def shutdown_telemetry() -> None:
    for processor in _processors:
        processor.shutdown()
    if _metric_reader:
        try:
            _metric_reader.shutdown(timeout_millis=1000)
        except Exception:
            pass


@contextmanager
def action_context(action_id: object, *, request_id: object = None):
    token = _action_id.set(opaque_id(action_id) or str(uuid.uuid4()))
    request_token = _request_id.set(opaque_id(request_id))
    try:
        yield
    finally:
        _action_id.reset(token)
        _request_id.reset(request_token)


def trace_metadata() -> dict:
    carrier = {}
    propagate.inject(carrier)
    return {
        **{
            key: value
            for key, value in carrier.items()
            if key in {"traceparent", "tracestate"}
        },
        "action_id": _action_id.get() or str(uuid.uuid4()),
        **({"request_id": _request_id.get()} if _request_id.get() else {}),
    }


@contextmanager
def invocation_context(context):
    host_trace = getattr(getattr(context, "trace_context", None), "trace_parent", None)
    token = _invocation.set(
        {
            "invocation_id": opaque_id(getattr(context, "invocation_id", None)),
            "traceparent": host_trace,
        }
    )
    try:
        yield
    finally:
        _invocation.reset(token)


@contextmanager
def _processing_stage_span(name: str):
    with trace.get_tracer("sonic.worker").start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield
        except Exception as exc:
            if getattr(exc, "_sonic_expected_cancellation", False):
                span.set_attribute("sonic.processing.cancellation", "processing_claim_lost")
                span.add_event("job.processing.claim_lost")
                diagnostic_event("job.processing.claim_lost")
            else:
                span.set_status(trace.StatusCode.ERROR)
                capture_exception(exc)
            raise


def processing_stage(name: str):
    """Time a worker phase inside its job span, including handled failures."""

    def decorate(function):
        if inspect.iscoroutinefunction(function):

            @wraps(function)
            async def asynchronous(*args, **kwargs):
                with _processing_stage_span(name):
                    return await function(*args, **kwargs)

            return asynchronous

        @wraps(function)
        def synchronous(*args, **kwargs):
            with _processing_stage_span(name):
                return function(*args, **kwargs)

        return synchronous

    return decorate


@contextmanager
def worker_span(name: str, metadata: dict | None = None, **identifiers):
    context = propagate.extract(metadata or {})
    invocation = _invocation.get() or {}
    host_span = trace.get_current_span(
        propagate.extract({"traceparent": invocation["traceparent"]})
        if invocation.get("traceparent")
        else None
    ).get_span_context()
    links = [trace.Link(host_span)] if host_span.is_valid else []
    with action_context(
        (metadata or {}).get("action_id"), request_id=(metadata or {}).get("request_id")
    ):
        attributes = approved_attributes(
            {
                **identifiers,
                "action_id": _action_id.get(),
                "request_id": _request_id.get(),
                "invocation_id": invocation.get("invocation_id"),
            }
        )
        with trace.get_tracer("sonic.worker").start_as_current_span(
            name,
            context=context,
            kind=trace.SpanKind.CONSUMER,
            attributes=attributes,
            links=links,
        ) as span:
            yield span


def emit_feature(
    feature: str,
    stage: str,
    *,
    user_id: object,
    action_id: object = None,
    event_id: object = None,
    **dimensions,
) -> None:
    if not _adoption_enabled:
        return
    user = opaque_user_id(user_id)
    if not user or feature not in FEATURES or stage not in STAGES:
        return
    action = opaque_id(action_id) or _action_id.get() or str(uuid.uuid4())
    attributes = approved_attributes(
        {
            **dimensions,
            "user_id": user,
            "action_id": action,
            "request_id": _request_id.get(),
        }
    )
    # Numeric log attributes become AppEvents.Measurements in Azure Monitor.
    # Store the version in Properties so both browser/Python imports agree.
    attributes.update(
        {
            "schema_version": "1",
            "feature": feature,
            "stage": stage,
            "timestamp": datetime.now(UTC).isoformat(),
            "event_id": opaque_id(event_id)
            or str(
                uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"{user}:{action}:{feature}:{stage}:{dimensions.get('milestone', '')}",
                )
            ),
            "microsoft.custom_event.name": EVENT_NAME,
        }
    )
    safe_log(_event_logger, logging.INFO, EVENT_NAME, attributes)


def safe_log(logger, level, message, attributes):
    global _emission_errors
    try:
        logger.log(level, message, extra=attributes)
    except Exception:
        _emission_errors += 1


def capture_exception(exc: BaseException, **identifiers) -> None:
    global _emission_errors
    if (
        not _diagnostics_enabled
        or getattr(exc, "_sonic_expected_cancellation", False)
        or getattr(exc, "_sonic_reported", False)
    ):
        return
    # The same exception often passes through a service, logging bridge and
    # request middleware. Give it one owner and one AppException envelope.
    try:
        exc._sonic_reported = True
    except AttributeError:
        pass
    try:
        attributes = {
            **exception_details(exc),
            **approved_attributes(
                {
                    "action_id": _action_id.get(),
                    "request_id": _request_id.get(),
                    "invocation_id": (_invocation.get() or {}).get("invocation_id"),
                    **identifiers,
                }
            ),
        }
        span = trace.get_current_span()
        if span.is_recording():
            span.set_attribute("sonic.exception.manually_reported", True)
            span.set_status(trace.Status(trace.StatusCode.ERROR))
            span.add_event("exception", {**attributes, "sonic.exception.manual": True})
        else:
            safe_log(
                _diagnostic_logger, logging.ERROR, "application.exception", attributes
            )
    except Exception:
        _emission_errors += 1


def diagnostic_event(event: str, **fields) -> None:
    if _diagnostics_enabled:
        safe_log(_diagnostic_logger, logging.INFO, event, approved_attributes(fields))
