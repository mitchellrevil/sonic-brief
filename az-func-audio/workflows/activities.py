"""Thin Durable activity adapters delegating to focused domain services."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

import azure.durable_functions as df

from container import container
from core.contracts import (
    BriefRequest,
    CondenseRequest,
    FailureReport,
    FailureScope,
    ReanalysisFinalization,
    SourceOutcome,
    SourcePollInput,
)
from core.errors import ClaimLostError, explain_failure
from core.job_status import DocumentStatus, JobStatus
from core.logging import get_logger
from core.observability import observed_invocation, raise_sanitized_failure
from services.evidence_builder import EvidenceSummaryError
from services.brief_generator import emit_reanalysis_outcome

logger = get_logger(__name__)


def extract_source_text(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Activity: extract document text or advance Speech transcription for one source."""
    request = SourcePollInput.from_dict(payload)
    with observed_invocation(
        "ExtractSourceText",
        span_name="processing.transcription",
        job_id=request.job_id,
    ):
        try:
            result = container.source_extractor().extract_step(request)
            return result.to_dict()
        except Exception as exc:
            raise_sanitized_failure(
                exc,
                "Could not checkpoint source extraction",
                job_id=request.job_id,
            )


def build_job_evidence(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Activity: combine ready sources into transcript + chunked evidence manifest."""
    job_id = str(payload["job_id"])
    generation = str(payload["generation"])
    with observed_invocation(
        "BuildJobEvidence",
        span_name="processing.process",
        job_id=job_id,
    ):
        try:
            manifest = container.evidence_builder().build_evidence(job_id, generation)
            return manifest.to_dict() if manifest is not None else None
        except ClaimLostError:
            return None
        except Exception as exc:
            raise_sanitized_failure(
                exc,
                "Could not build job evidence",
                job_id=job_id,
            )


def condense_evidence(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Activity: condense a bin-packed batch of evidence chunks into one artifact."""
    request = CondenseRequest.from_dict(payload)
    with observed_invocation(
        "CondenseEvidence",
        span_name="processing.analysis",
        job_id=request.job_id,
    ):
        try:
            chunk = container.evidence_builder().condense_chunks(request)
            return chunk.to_dict()
        except Exception as exc:
            if not isinstance(exc, ClaimLostError):
                logger.error(
                    "file_evidence_summary.failed",
                    stage="summarise_file_evidence",
                    job_id=request.job_id,
                    **{"error.type": exc.code if isinstance(exc, EvidenceSummaryError) else type(exc).__name__},
                )
            raise_sanitized_failure(
                exc,
                "Could not condense job evidence",
                job_id=request.job_id,
            )


def generate_job_brief(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Activity: generate and publish a brief for initial processing or reanalysis."""
    request = BriefRequest.from_dict(payload)
    operation_id = request.reanalysis.operation_id if request.reanalysis else None
    telemetry_ctx = (
        request.reanalysis.telemetry_context
        if request.reanalysis and isinstance(request.reanalysis.telemetry_context, dict)
        else None
    )
    span_name = (
        "reprocessing.process"
        if request.reanalysis is not None
        else "processing.analysis"
    )
    with observed_invocation(
        "GenerateJobBrief",
        span_name=span_name,
        telemetry_context=telemetry_ctx,
        job_id=request.job_id,
        operation_id=operation_id,
    ):
        try:
            outcome = asyncio.run(
                container.brief_generator().generate_and_publish(request)
            )
            return outcome.to_dict()
        except Exception as exc:
            raise_sanitized_failure(
                exc,
                "Could not generate job brief",
                job_id=request.job_id,
                operation_id=operation_id,
            )


def record_pipeline_failure(payload: Dict[str, Any]) -> Optional[str]:
    """Activity: persist source, job, or reanalysis failure state and release locks."""
    report = FailureReport.from_dict(payload)
    operation_id = report.reanalysis.operation_id if report.reanalysis else None
    with observed_invocation(
        "RecordPipelineFailure",
        span_name="processing.process",
        job_id=report.job_id,
        operation_id=operation_id,
    ):
        job_store = container.job_store
        try:
            if report.scope == FailureScope.SOURCE:
                assert report.source_id is not None
                status = job_store.record_source_interruption(
                    report.job_id,
                    report.generation,
                    report.source_id,
                    failure=report.failure,
                )
                if status == "waiting":
                    return SourceOutcome.WAITING
                if status == DocumentStatus.PROCESSED:
                    return SourceOutcome.READY
                return SourceOutcome.FAILED

            if report.scope == FailureScope.REANALYSIS:
                _record_reanalysis_failure(job_store, report)
                return None

            failure = report.failure or explain_failure(TimeoutError())
            job_store.fail_initial_run(report.job_id, report.generation, failure)
            return None
        except ClaimLostError:
            return SourceOutcome.CANCELLED if report.scope == FailureScope.SOURCE else None
        except Exception as exc:
            raise_sanitized_failure(
                exc,
                "Could not record pipeline failure",
                job_id=report.job_id,
                operation_id=operation_id,
            )


def finalize_reanalysis(payload: Dict[str, Any]) -> None:
    """Activity: mark a committed reanalysis operation succeeded and release its lock."""
    request = ReanalysisFinalization.from_dict(payload)
    options = request.reanalysis
    telemetry_ctx = (
        options.telemetry_context
        if isinstance(options.telemetry_context, dict)
        else None
    )
    with observed_invocation(
        "FinalizeReanalysis",
        span_name="reprocessing.process",
        telemetry_context=telemetry_ctx,
        job_id=request.job_id,
        operation_id=options.operation_id,
    ):
        try:
            job_store = container.job_store
            job_store.mark_reanalysis_succeeded(
                options.operation_id,
                output_job_id=request.output_job_id,
                analysis_attempt_number=request.attempt_number,
            )
            job_store.release_reanalysis_lock(request.job_id, options.operation_id)
            emit_reanalysis_outcome(options, job_id=request.job_id, stage="succeeded")
        except Exception as exc:
            raise_sanitized_failure(
                exc,
                "Could not finalize reanalysis operation",
                job_id=request.job_id,
                operation_id=options.operation_id,
            )


def _record_reanalysis_failure(job_store: Any, report: FailureReport) -> None:
    options = report.reanalysis
    failure = report.failure or explain_failure(TimeoutError())
    reason = str(failure.get("reason") or "Reprocessing failed")

    if options is not None:
        operation = job_store.mark_reanalysis_failed(options.operation_id, reason)
        job_store.release_reanalysis_lock(report.job_id, options.operation_id)
        if isinstance(operation, dict) and operation.get("status") == "succeeded":
            return
        emit_reanalysis_outcome(options, job_id=report.job_id, stage="failed")

    # Clear analysis_in_progress on the source job while preserving its existing status.
    try:
        job = job_store.get_job_by_id(report.job_id)
        if isinstance(job, dict):
            prior_status = job.get("status", JobStatus.ERROR)
            if prior_status == JobStatus.ANALYSING:
                prior_status = (
                    JobStatus.COMPLETED
                    if job.get("analysis_file_path")
                    else JobStatus.FAILED
                )
            job_store.update_job_status(
                report.job_id,
                prior_status,
                analysis_in_progress=False,
                error_message=reason,
            )
    except Exception as exc:
        logger.warning(
            "reprocess.failure_status_update_failed",
            job_id=report.job_id,
            error=str(exc),
            error_type=type(exc).__name__,
            exc_info=True,
        )


def register_activities(blueprint: df.Blueprint) -> None:
    """Register the six Durable activities on the shared blueprint."""
    blueprint.function_name("ExtractSourceText")(
        blueprint.activity_trigger(input_name="payload")(extract_source_text)
    )
    blueprint.function_name("BuildJobEvidence")(
        blueprint.activity_trigger(input_name="payload")(build_job_evidence)
    )
    blueprint.function_name("CondenseEvidence")(
        blueprint.activity_trigger(input_name="payload")(condense_evidence)
    )
    blueprint.function_name("GenerateJobBrief")(
        blueprint.activity_trigger(input_name="payload")(generate_job_brief)
    )
    blueprint.function_name("FinalizeReanalysis")(
        blueprint.activity_trigger(input_name="payload")(finalize_reanalysis)
    )
    blueprint.function_name("RecordPipelineFailure")(
        blueprint.activity_trigger(input_name="payload")(record_pipeline_failure)
    )
