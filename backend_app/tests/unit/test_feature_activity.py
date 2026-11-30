from datetime import UTC, datetime
from pathlib import Path
import threading
import time
import uuid

import pytest

from app.core import telemetry
from app.services.analytics.activity_calculations import (
    adoption_report,
    daily_summaries,
    london_day,
    merge_daily_summary,
)


def event(user, timestamp, feature="analysis_edit", stage="succeeded", **dimensions):
    return {
        "user_id": user,
        "timestamp": timestamp,
        "feature": feature,
        "stage": stage,
        "event_id": str(uuid.uuid4()),
        "action_id": str(uuid.uuid4()),
        **dimensions,
    }


def test_replay_is_idempotent_and_repeat_users_require_distinct_london_days():
    first = event("user-a", "2026-06-01T23:30:00+00:00")
    events = [
        first,
        first,
        event("user-a", "2026-06-02T10:00:00+00:00"),
        event("user-a", "2026-06-02T23:30:00+00:00"),
        event("user-b", "2026-06-02T10:00:00+00:00", stage="exposed"),
        event("user-a", "2026-06-02T10:00:00+00:00", stage="exposed"),
    ]
    summaries = daily_summaries(events, datetime(2026, 6, 3, tzinfo=UTC))
    report = adoption_report(summaries, ["analysis_edit"], set())
    feature = report["features"][0]
    assert feature["successful_users"] == 1
    assert feature["total_uses"] == 3
    assert feature["repeat_users"] == 1
    assert feature["exposed_users"] == 2
    assert feature["observed_adoption"] == 0.5


@pytest.mark.parametrize(
    "timestamp,expected",
    [
        ("2026-03-29T00:59:59+00:00", "2026-03-29"),
        ("2026-03-29T23:15:00+00:00", "2026-03-30"),
        ("2026-10-25T00:30:00+00:00", "2026-10-25"),
        ("2026-10-25T01:30:00+00:00", "2026-10-25"),
        ("2026-10-25T23:30:00+00:00", "2026-10-25"),
    ],
)
def test_london_midnight_and_dst(timestamp, expected):
    assert london_day(timestamp) == expected


def test_cancelled_recording_and_queued_reprocessing_are_not_successful_adoption():
    events = [
        event("user", "2026-06-01T12:00:00Z", "recording_hybrid", "cancelled"),
        event("user", "2026-06-01T12:00:00Z", "reprocessing", milestone="queued"),
        event("user", "2026-06-01T12:00:00Z", "chat_patch", milestone="approved"),
    ]
    report = adoption_report(
        daily_summaries(events, datetime(2026, 6, 1, tzinfo=UTC)),
        [
            "recording_hybrid",
            "reprocessing",
            "chat_patch",
            "teams_import",
            "voice_isolation",
        ],
        {"teams_import"},
    )
    assert report["total_uses"] == 0
    assert report["features"][3]["availability"] == "unavailable"
    assert report["features"][4]["availability"] == "unknown"


def test_export_redaction_removes_content_queries_names_and_arbitrary_dimensions():
    user = str(uuid.uuid4())
    attrs = telemetry.approved_attributes(
        {
            "user_id": user,
            "email": "private@example.org",
            "file_name": "private meeting.wav",
            "chat_text": "private",
            "http.url": "https://storage.blob.core.windows.net/private.wav?sig=secret",
            "source": "arbitrary",
            "db.statement": "private",
            "request.body": "private",
        }
    )
    assert attrs == {
        "user_id": user,
        "http.url": "https://storage.blob.core.windows.net/[resource]",
    }


@pytest.mark.parametrize("code", ["APPROVAL_RESUME_NOT_FOUND", "APITimeoutError", "rate_limit_exceeded"])
def test_chat_failure_export_retains_only_explicit_known_codes(code):
    assert telemetry.chat_run_failure_code(code) == code
    assert telemetry.approved_attributes({"error_code": code, "message": "private"}) == {"error_code": code}


@pytest.mark.parametrize("code", [None, "private@example.org token=secret", {"code": "APITimeoutError"}])
def test_unknown_chat_failure_codes_remain_diagnostic_without_raw_text(code):
    assert telemetry.chat_run_failure_code(code) == "CHAT_RUN_ERROR_UNSPECIFIED"
    assert telemetry.approved_attributes({"error_code": code}) == {}
    assert telemetry.approved_attributes({"error_code": telemetry.chat_run_failure_code(code)}) == {"error_code": "CHAT_RUN_ERROR_UNSPECIFIED"}


def test_exception_keeps_type_and_location_without_message_or_source_text():
    try:
        raise ValueError("private@example.org token=secret")
    except ValueError as exc:
        details = telemetry.exception_details(exc)
    assert details["exception.type"] == "ValueError"
    assert "test_feature_activity.py" in details["exception.stacktrace"]
    assert "private" not in str(details)
    assert "secret" not in str(details)


@pytest.mark.parametrize(
    "identity",
    [
        "11111111-1111-4111-8111-111111111111",
        "user_1720000000000",
        "entra_11111111-1111-4111-8111-111111111111_22222222-2222-4222-8222-222222222222",
    ],
)
def test_canonical_auth_user_id_survives_emission_without_relaxing_other_ids(
    monkeypatch, identity
):
    from unittest.mock import Mock

    logger = Mock()
    monkeypatch.setattr(telemetry, "_adoption_enabled", True)
    monkeypatch.setattr(telemetry, "_event_logger", logger)
    telemetry.emit_feature("analysis_edit", "succeeded", user_id=identity)
    attributes = logger.log.call_args.kwargs["extra"]
    assert attributes["user_id"] == identity
    assert telemetry.approved_attributes({"user_id": identity}) == {"user_id": identity}
    if not identity.startswith("11111111"):
        assert telemetry.opaque_id(identity) is None
    else:
        assert telemetry.opaque_id(identity) == identity
    assert (
        telemetry.approved_attributes(
            {
                "event_id": "entra_11111111-1111-4111-8111-111111111111_22222222-2222-4222-8222-222222222222"
            }
        )
        == {}
    )


@pytest.mark.parametrize(
    "identity", ["private@example.org", "entra_not-a-tenant_not-an-object", "user_name"]
)
def test_content_and_unrecognized_user_identifiers_remain_rejected(identity):
    assert telemetry.opaque_user_id(identity) is None


def test_canonical_template_identifiers_are_kept_only_in_the_template_field():
    identifier = "subcategory_1720000000000_11111111111141118111111111111111"
    assert telemetry.approved_attributes({"template_id": identifier}) == {
        "template_id": identifier
    }
    assert (
        telemetry.approved_attributes({"event_id": identifier, "job_id": identifier})
        == {}
    )
    assert telemetry.opaque_template_id("subcategory_private@example.org") is None


def test_exporter_outage_and_saturation_do_not_block_producers_or_shutdown():
    entered = threading.Event()
    release = threading.Event()

    class UnavailableExporter:
        def export(self, records):
            entered.set()
            release.wait(5)
            raise OSError("offline")

    processor = telemetry.BoundedExport(
        UnavailableExporter(), "test", capacity=4, batch_delay=0.01
    )
    processor._offer("first")
    assert entered.wait(1)
    started = time.monotonic()
    for _ in range(1000):
        processor._offer("record")
    assert time.monotonic() - started < 0.1
    assert processor.queue.qsize() == 4
    assert processor.dropped == 996
    started = time.monotonic()
    processor.shutdown()
    assert time.monotonic() - started < 1.5
    release.set()


def test_api_worker_transport_and_calculation_contracts_match():
    root = Path(__file__).resolve().parents[2]
    assert (root / "app/core/telemetry.py").read_text() == (
        root.parent / "az-func-audio/core/telemetry.py"
    ).read_text()
    assert (root / "app/services/analytics/activity_calculations.py").read_text() == (
        root.parent / "az-func-audio/usage/daily_summaries.py"
    ).read_text()


def test_daily_replay_preserves_counts_after_partial_raw_expiry():
    first = event("user", "2026-06-01T00:00:01Z", milestone="saved")
    second = event("user", "2026-06-01T20:00:00Z", milestone="saved")
    now = datetime(2026, 7, 1, 12, tzinfo=UTC)
    previous = daily_summaries([first, second], now)[0]
    surviving_raw = daily_summaries([second], now)[0]
    replay = merge_daily_summary(surviving_raw, previous)
    assert replay["successes"] == 2
    assert replay["stages"]["succeeded"] == 2
    assert replay["milestones"] == {"succeeded:saved": 2}
    assert merge_daily_summary(surviving_raw, replay) == replay
    assert replay["ttl"] < 365 * 86400


def test_azure_custom_event_envelope_preserves_contract_in_properties():
    from azure.monitor.opentelemetry.exporter.export.logs._exporter import (
        _convert_log_to_envelope,
    )
    from opentelemetry._logs import LogRecord
    from opentelemetry.sdk._logs import ReadableLogRecord
    from opentelemetry.sdk.resources import Resource

    contract = {
        **event(str(uuid.uuid4()), "2026-10-07T12:00:00Z"),
        "schema_version": "1",
        "microsoft.custom_event.name": telemetry.EVENT_NAME,
    }
    record = ReadableLogRecord(
        log_record=LogRecord(body=telemetry.EVENT_NAME, attributes=contract),
        resource=Resource({"service.name": "sonic-api"}),
    )
    envelope = _convert_log_to_envelope(record)
    assert envelope.data.base_type == "EventData"
    assert envelope.data.base_data.name == telemetry.EVENT_NAME
    assert envelope.data.base_data.properties["schema_version"] == "1"
    assert envelope.data.base_data.properties["event_id"] == contract["event_id"]
    assert envelope.tags["ai.cloud.role"] == "sonic-api"


def test_sdk_emission_errors_do_not_escape_into_business_actions(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(telemetry, "_adoption_enabled", True)
    monkeypatch.setattr(
        telemetry._event_logger,
        "log",
        Mock(side_effect=RuntimeError("SDK unavailable")),
    )
    previous = telemetry._emission_errors
    telemetry.emit_feature("analysis_edit", "succeeded", user_id=str(uuid.uuid4()))
    assert telemetry._emission_errors == previous + 1


def test_w3c_browser_request_parent_is_carried_to_worker_and_host_link(monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.trace import TracerProvider, SpanProcessor
    from app.core.middleware import RequestContextMiddleware

    class CapturedSpans(SpanProcessor):
        def __init__(self):
            self.spans = []

        def on_end(self, span):
            self.spans.append(span)

    provider = TracerProvider()
    captured = CapturedSpans()
    provider.add_span_processor(captured)
    monkeypatch.setattr(
        telemetry.trace,
        "get_tracer",
        lambda *args, **kwargs: provider.get_tracer("test"),
    )
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    persisted = {}

    @app.post("/api/v1/jobs")
    def submit_job():
        persisted.update(telemetry.trace_metadata())
        return {"accepted": True}

    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=provider, exclude_spans=["send", "receive"]
    )
    action, request, job, invocation = [str(uuid.uuid4()) for _ in range(4)]
    browser_trace = "1" * 32
    response = TestClient(app).post(
        "/api/v1/jobs",
        headers={
            "traceparent": f"00-{browser_trace}-{'2' * 16}-01",
            "X-Activity-ID": action,
            "X-Request-ID": request,
        },
    )
    assert response.status_code == 200
    assert persisted["action_id"] == action
    assert persisted["request_id"] == request
    host_trace = f"00-{'3' * 32}-{'4' * 16}-01"
    with telemetry.invocation_context(
        SimpleNamespace(
            invocation_id=invocation,
            trace_context=SimpleNamespace(trace_parent=host_trace),
        )
    ):
        with telemetry.worker_span("processing.process", persisted, job_id=job):
            pass
    worker = captured.spans[-1]
    assert f"{worker.context.trace_id:032x}" == browser_trace
    assert f"{worker.parent.span_id:016x}" == persisted["traceparent"].split("-")[2]
    assert worker.attributes["request_id"] == request
    assert worker.attributes["invocation_id"] == invocation
    assert worker.links[0].context.trace_id == int("3" * 32, 16)


def test_admin_recovery_is_reported_separately_from_user_adoption():
    rows = daily_summaries(
        [
            event(
                "admin",
                "2026-10-07T12:00:00Z",
                "reprocessing",
                milestone="completed",
                initiator="administrator_recovery",
                source="upload",
            ),
            event(
                "user",
                "2026-10-07T12:00:00Z",
                "reprocessing",
                milestone="completed",
                initiator="user",
                source="recording",
            ),
        ],
        datetime(2026, 10, 7, tzinfo=UTC),
    )
    report = adoption_report(rows, ["reprocessing"], set())
    assert report["total_uses"] == 1
    assert report["successful_users"] == 1
    assert report["features"][0]["uses_by_source"] == {"recording": 1}
    assert report["features"][0]["uses_by_initiator"] == {
        "user": 1,
        "administrator_recovery": 1,
    }


def test_unsupported_capabilities_are_unavailable_and_excluded_from_eligibility():
    rows = daily_summaries(
        [
            event(
                "unsupported",
                "2026-10-07T12:00:00Z",
                "voice_isolation",
                stage="exposed",
                availability="unavailable",
            ),
        ],
        datetime(2026, 10, 7, tzinfo=UTC),
    )
    report = adoption_report(rows, ["voice_isolation"], set())
    assert report["features"][0]["availability"] == "unavailable"
    rows += daily_summaries(
        [
            event(
                "supported", "2026-10-07T12:00:00Z", "voice_isolation", stage="exposed"
            ),
            event(
                "supported",
                "2026-10-07T12:00:00Z",
                "voice_isolation",
                milestone="applied",
            ),
        ],
        datetime(2026, 10, 7, tzinfo=UTC),
    )
    observed = adoption_report(rows, ["voice_isolation"], set())["features"][0]
    assert observed["exposed_users"] == 1
    assert observed["observed_adoption"] == 1


def test_same_exception_has_one_sanitized_span_event(monkeypatch):
    from azure.monitor.opentelemetry.exporter.export.trace._exporter import (
        _convert_span_events_to_envelopes,
    )
    from opentelemetry.sdk.trace import TracerProvider
    from unittest.mock import Mock

    monkeypatch.setattr(telemetry, "_diagnostics_enabled", True)
    exporter = Mock()
    processor = telemetry.BoundedExport(exporter, "test")
    snapshots = []
    monkeypatch.setattr(processor, "_offer", snapshots.append)
    provider = TracerProvider()
    provider.add_span_processor(processor)
    with provider.get_tracer("test").start_as_current_span("chat.response") as span:
        error = ValueError("private@example.org secret")
        telemetry.capture_exception(error, error_code="APPROVAL_RESUME_NOT_FOUND")
        telemetry.capture_exception(error)
        span.record_exception(error)  # Instrumentors can also report it.
    assert len(snapshots[0].events) == 1
    assert snapshots[0].events[0].attributes["exception.type"] == "ValueError"
    assert snapshots[0].events[0].attributes["error_code"] == "APPROVAL_RESUME_NOT_FOUND"
    assert "secret" not in str(snapshots[0].events[0].attributes)
    envelope = _convert_span_events_to_envelopes(snapshots[0])[0]
    details = envelope.data.base_data.exceptions[0]
    assert details.type_name == "ValueError"
    assert details.message == "ValueError"
    assert "test_feature_activity.py" in details.stack
    assert "secret" not in details.stack
    processor.shutdown()


def test_malformed_instrumentor_span_cannot_fail_business_outcome(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(telemetry, "_diagnostics_enabled", True)
    processor = telemetry.BoundedExport(Mock(), "test")
    processor.on_end(object())
    assert processor.errors == 1
    processor.shutdown()


def test_exporter_requests_are_suppressed_to_prevent_recursive_telemetry():
    from opentelemetry.instrumentation.utils import is_instrumentation_enabled
    from opentelemetry.sdk.trace.export import SpanExportResult

    exported = threading.Event()
    observed = []

    class Exporter:
        def export(self, records):
            observed.append(is_instrumentation_enabled())
            exported.set()
            return SpanExportResult.SUCCESS

    processor = telemetry.BoundedExport(Exporter(), "test", batch_delay=0.01)
    processor._offer("record")
    assert exported.wait(1)
    assert observed == [False]
    assert is_instrumentation_enabled()
    processor.shutdown()


def test_exporter_batches_bursts_and_flushes_without_waiting_for_the_batch_delay():
    from opentelemetry.sdk.trace.export import SpanExportResult

    batches = []

    class Exporter:
        def export(self, records):
            batches.append(list(records))
            return SpanExportResult.SUCCESS

    processor = telemetry.BoundedExport(Exporter(), "test", batch_delay=5)
    for number in range(40):
        processor._offer(number)
    started = time.monotonic()
    assert processor.force_flush(timeout_millis=1000)
    assert time.monotonic() - started < 1
    assert batches == [list(range(40))]
    processor.shutdown()


def test_small_trace_batches_preserve_order_and_finite_flush():
    from opentelemetry.sdk.trace.export import SpanExportResult

    batches = []

    class Exporter:
        def export(self, records):
            batches.append(list(records))
            return SpanExportResult.SUCCESS

    processor = telemetry.BoundedExport(
        Exporter(), "traces", batch_delay=5, max_batch_size=16
    )
    try:
        for number in range(40):
            processor._offer(number)
        assert processor.force_flush(timeout_millis=1000)
        assert [len(batch) for batch in batches] == [16, 16, 8]
        assert [record for batch in batches for record in batch] == list(range(40))
        assert processor.dropped == 0
        assert processor.errors == 0
    finally:
        processor.shutdown()


def test_exporter_outage_preserves_api_streaming_and_instrumented_worker_outcomes(
    monkeypatch,
):
    import logging

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk.trace import TracerProvider
    from starlette.responses import StreamingResponse

    entered = threading.Event()
    release = threading.Event()

    class UnavailableExporter:
        def export(self, records):
            entered.set()
            release.wait(5)
            raise OSError("Controlled exporter outage")

    processor = telemetry.BoundedExport(
        UnavailableExporter(), "synthetic", capacity=4, batch_delay=0.01
    )
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(processor)
    logs = LoggerProvider(shutdown_on_exit=False)
    logs.add_log_record_processor(processor)
    activity = logging.Logger("synthetic.activity", logging.INFO)
    activity.addHandler(LoggingHandler(logger_provider=logs))
    monkeypatch.setattr(telemetry, "_diagnostics_enabled", True)
    monkeypatch.setattr(telemetry, "_adoption_enabled", True)
    monkeypatch.setattr(telemetry, "_event_logger", activity)
    monkeypatch.setattr(telemetry, "_safe_segments", telemetry._safe_segments)
    monkeypatch.setattr(telemetry.trace, "get_tracer_provider", lambda: provider)
    user_id = str(uuid.uuid4())
    app = FastAPI()

    @app.get("/synthetic")
    async def action():
        telemetry.emit_feature("analysis_edit", "succeeded", user_id=user_id)
        return {"accepted": True}

    @app.get("/synthetic/stream")
    async def stream():
        async def chunks():
            yield "data: first\n\n"
            telemetry.emit_feature("analysis_chat", "succeeded", user_id=user_id)
            yield "data: completed\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    @telemetry.processing_stage("processing.analysis")
    def worker_action():
        telemetry.emit_feature("processing", "succeeded", user_id=user_id)
        return "completed"

    telemetry.instrument_api(app)
    try:
        processor._offer("Start controlled outage")
        assert entered.wait(1)
        for _ in range(4):
            processor._offer("Fill bounded queue")
        started = time.monotonic()
        with TestClient(app) as client:
            response = client.get("/synthetic")
            streamed = client.get("/synthetic/stream")
        with telemetry.worker_span("processing.process", job_id=str(uuid.uuid4())):
            outcome = worker_action()
        assert time.monotonic() - started < 2
        assert not release.is_set()
        assert response.status_code == 200
        assert response.json() == {"accepted": True}
        assert streamed.status_code == 200
        assert streamed.text == "data: first\n\ndata: completed\n\n"
        assert outcome == "completed"
        assert processor.queue.qsize() == 4
        assert processor.dropped >= 6
    finally:
        release.set()
        processor.shutdown()


def test_legacy_template_reference_is_opaque_and_repeatable():
    from app.core.telemetry import opaque_template_id
    import hashlib

    legacy = "subcategory_1720000000000_Private meeting name"
    expected = "template_sha256_" + hashlib.sha256(legacy.encode()).hexdigest()
    assert opaque_template_id(legacy) == expected
    assert opaque_template_id(expected) == expected
    assert opaque_template_id("Private meeting name") is None


def test_metric_collection_drops_private_dimensions_and_bounds_series(monkeypatch):
    from unittest.mock import Mock

    import azure.monitor.opentelemetry.exporter as azure_exporters
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace import TracerProvider

    reader = InMemoryMetricReader()
    providers = []
    monkeypatch.setenv("SONIC_ADOPTION_ENABLED", "true")
    monkeypatch.setenv("SONIC_DIAGNOSTICS_ENABLED", "false")
    monkeypatch.setenv(
        "SONIC_MONITOR_CONNECTION_STRING",
        "InstrumentationKey=11111111-1111-4111-8111-111111111111",
    )
    monkeypatch.setattr(telemetry, "_initialized", False)
    monkeypatch.setattr(telemetry, "_adoption_enabled", False)
    monkeypatch.setattr(telemetry, "_diagnostics_enabled", False)
    monkeypatch.setattr(telemetry, "_processors", [])
    monkeypatch.setattr(telemetry, "_metric_reader", None)
    monkeypatch.setattr(azure_exporters, "AzureMonitorLogExporter", Mock())
    monkeypatch.setattr(azure_exporters, "AzureMonitorTraceExporter", Mock())
    monkeypatch.setattr(azure_exporters, "AzureMonitorMetricExporter", Mock())
    monkeypatch.setattr(
        telemetry, "PeriodicExportingMetricReader", lambda *args, **kwargs: reader
    )
    monkeypatch.setattr(telemetry, "set_logger_provider", Mock())
    monkeypatch.setattr(telemetry.trace, "set_tracer_provider", Mock())
    monkeypatch.setattr(telemetry.metrics, "set_meter_provider", providers.append)
    monkeypatch.setattr(
        telemetry.metrics,
        "get_meter",
        lambda name: providers[0].get_meter(name),
    )
    # Keep the process-owned application's logger handlers unchanged by this
    # initialization test, while exercising the actual MeterProvider setup.
    monkeypatch.setattr(telemetry, "_event_logger", Mock())
    monkeypatch.setattr(telemetry, "_diagnostic_logger", Mock())
    monkeypatch.setattr(telemetry.atexit, "register", Mock())
    telemetry.initialize_telemetry("synthetic")
    assert telemetry._adoption_enabled
    histogram = (
        providers[0].get_meter("synthetic").create_histogram("http.server.duration")
    )
    tracer = TracerProvider().get_tracer("synthetic")
    try:
        # Recording inside a sampled span exercises exemplar collection too.
        with tracer.start_as_current_span("GET"):
            for identifier in range(4000):
                histogram.record(
                    3,
                    {
                        "http.method": "GET",
                        "http.status_code": 200,
                        "http.target": f"/files/private-{identifier}.txt",
                        "user_id": str(uuid.uuid4()),
                        "email": "private@example.test",
                    },
                )
        collected = reader.get_metrics_data()
        points = [
            point
            for resource in collected.resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
            if metric.name == "http.server.duration"
            for point in metric.data.data_points
        ]
        assert len(points) == 1
        assert points[0].count == 4000
        assert points[0].sum == 12000
        assert points[0].attributes == {
            "http.method": "GET",
            "http.status_code": 200,
        }
        assert not points[0].exemplars
        assert "private" not in collected.to_json()
    finally:
        providers[0].shutdown()
        telemetry.shutdown_telemetry()
