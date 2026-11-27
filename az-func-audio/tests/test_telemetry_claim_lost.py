from unittest.mock import Mock

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from core import telemetry
from jobs.job_records import ProcessingClaimLost


@pytest.fixture
def exported_spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry.trace, "get_tracer", provider.get_tracer)
    monkeypatch.setattr(telemetry, "_diagnostics_enabled", True)
    yield exporter
    provider.shutdown()


def test_processing_stage_reports_claim_loss_as_cancellation(exported_spans):
    error = ProcessingClaimLost("claim no longer current")

    @telemetry.processing_stage("processing.analysis")
    def run():
        raise error

    with pytest.raises(ProcessingClaimLost) as raised:
        run()

    assert raised.value is error
    span, = exported_spans.get_finished_spans()
    assert span.status.status_code == StatusCode.UNSET
    assert span.attributes["sonic.processing.cancellation"] == "processing_claim_lost"
    assert [event.name for event in span.events] == ["job.processing.claim_lost"]


@pytest.mark.asyncio
async def test_processing_stage_captures_unexpected_async_exceptions(exported_spans):
    error = RuntimeError("unexpected")

    @telemetry.processing_stage("processing.transcription")
    async def run():
        raise error

    with pytest.raises(RuntimeError) as raised:
        await run()

    assert raised.value is error
    span, = exported_spans.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    event, = span.events
    assert event.name == "exception"
    assert event.attributes["sonic.exception.manual"] is True


def test_capture_exception_directly_suppresses_processing_claim_loss(monkeypatch):
    monkeypatch.setattr(telemetry, "_diagnostics_enabled", True)
    current_span = Mock()
    monkeypatch.setattr(telemetry.trace, "get_current_span", Mock(return_value=current_span))
    logged = Mock()
    monkeypatch.setattr(telemetry, "safe_log", logged)

    telemetry.capture_exception(ProcessingClaimLost("deleted mid-flight"))

    current_span.add_event.assert_not_called()
    logged.assert_not_called()
