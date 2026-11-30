"""Pure, deterministic Durable Functions orchestrators.

One unified workflow (`RunJobPipeline`) handles both initial upload processing
and queued reanalysis, sharing brief generation, retries, and failure recording.
"""

from __future__ import annotations

from typing import List

import azure.durable_functions as df

from core.contracts import (
    BriefOutcomeStatus,
    BriefRequest,
    BriefResult,
    CondenseRequest,
    EvidenceChunk,
    EvidenceManifest,
    FailureReport,
    FailureScope,
    JobPipelineInput,
    PipelineMode,
    ReanalysisFinalization,
    SourceOutcome,
    SourcePollInput,
    SourceStepResult,
)
from core.errors import explain_failure
from core.retry import (
    MODEL_RETRY,
    PERSISTENCE_RETRY,
    POLL_CONTINUE_AS_NEW_THRESHOLD,
    SPEECH_RETRY,
    poll_delay_for_attempt,
)
from services.evidence_builder import pack_evidence_batches


def run_job_pipeline(context: df.DurableOrchestrationContext):
    """Unified orchestration for initial uploads and reanalysis runs."""
    pipeline = JobPipelineInput.from_dict(context.get_input())
    try:
        if pipeline.mode == PipelineMode.REANALYSIS:
            yield from _run_reanalysis_pipeline(context, pipeline)
        else:
            yield from _run_initial_pipeline(context, pipeline)
    except Exception:
        scope = (
            FailureScope.REANALYSIS
            if pipeline.mode == PipelineMode.REANALYSIS
            else FailureScope.JOB
        )
        report = FailureReport(
            scope=scope,
            job_id=pipeline.job_id,
            generation=pipeline.generation,
            failure=explain_failure(TimeoutError()),
            reanalysis=pipeline.reanalysis,
        )
        yield context.call_activity_with_retry(
            "RecordPipelineFailure", PERSISTENCE_RETRY, report.to_dict()
        )


def _run_initial_pipeline(
    context: df.DurableOrchestrationContext, pipeline: JobPipelineInput
):
    # Stage 1: Extract text / transcribe every pending source with bounded fan-out.
    pending = iter(pipeline.pending_source_ids)
    active = []
    while True:
        while len(active) < pipeline.max_active_sources:
            source_id = next(pending, None)
            if source_id is None:
                break
            poll_input = SourcePollInput(
                job_id=pipeline.job_id,
                generation=pipeline.generation,
                source_id=source_id,
            )
            active.append(
                context.call_sub_orchestrator(
                    "PollSourceExtraction", poll_input.to_dict()
                )
            )
        if not active:
            break
        finished = yield context.task_any(list(active))
        active.remove(finished)
        # task_any resolves with the winning task even when it failed.
        if isinstance(finished.result, Exception):
            raise RuntimeError("Could not settle source extraction")

    # Stage 2: Combine ready sources and build the chunked evidence manifest.
    raw_manifest = yield context.call_activity_with_retry(
        "BuildJobEvidence",
        PERSISTENCE_RETRY,
        {"job_id": pipeline.job_id, "generation": pipeline.generation},
    )
    if not raw_manifest:
        return
    manifest = EvidenceManifest.from_dict(raw_manifest)

    # Stage 3: Bin-packed map-reduce condensation when evidence exceeds model budget.
    chunks: List[EvidenceChunk] = list(manifest.chunks)
    while len(chunks) > 1:
        batches = pack_evidence_batches(chunks)
        condensed: List[EvidenceChunk] = []
        for index in range(0, len(batches), pipeline.max_active_summaries):
            window = batches[index : index + pipeline.max_active_summaries]
            tasks = [
                context.call_activity_with_retry(
                    "CondenseEvidence",
                    MODEL_RETRY,
                    CondenseRequest(
                        job_id=pipeline.job_id,
                        generation=pipeline.generation,
                        chunks=batch,
                    ).to_dict(),
                )
                for batch in window
            ]
            raw_results = yield context.task_all(tasks)
            condensed.extend(EvidenceChunk.from_dict(item) for item in raw_results)
        chunks = condensed

    # Stage 4: Generate and publish the brief (shared with reanalysis).
    brief_request = BriefRequest(
        mode=PipelineMode.INITIAL,
        job_id=pipeline.job_id,
        generation=pipeline.generation,
        transcript_ref=manifest.transcript_ref,
        evidence_chunk=chunks[0],
    )
    raw_outcome = yield context.call_activity_with_retry(
        "GenerateJobBrief", MODEL_RETRY, brief_request.to_dict()
    )
    outcome = BriefResult.from_dict(raw_outcome)
    if outcome.status == BriefOutcomeStatus.FAILED:
        report = FailureReport(
            scope=FailureScope.JOB,
            job_id=pipeline.job_id,
            generation=pipeline.generation,
            failure=outcome.failure or explain_failure("The operation could not be completed."),
        )
        yield context.call_activity_with_retry(
            "RecordPipelineFailure", PERSISTENCE_RETRY, report.to_dict()
        )


def _run_reanalysis_pipeline(
    context: df.DurableOrchestrationContext, pipeline: JobPipelineInput
):
    brief_request = BriefRequest(
        mode=PipelineMode.REANALYSIS,
        job_id=pipeline.job_id,
        generation=pipeline.generation,
        reanalysis=pipeline.reanalysis,
    )
    raw_outcome = yield context.call_activity_with_retry(
        "GenerateJobBrief", MODEL_RETRY, brief_request.to_dict()
    )
    outcome = BriefResult.from_dict(raw_outcome)
    if outcome.status == BriefOutcomeStatus.COMPLETED:
        if pipeline.reanalysis is not None:
            finalization = ReanalysisFinalization(
                job_id=pipeline.job_id,
                output_job_id=outcome.output_job_id or pipeline.job_id,
                attempt_number=outcome.attempt_number,
                reanalysis=pipeline.reanalysis,
            )
            try:
                yield context.call_activity_with_retry(
                    "FinalizeReanalysis", PERSISTENCE_RETRY, finalization.to_dict()
                )
            except Exception:
                # Brief is already committed; never turn a published brief into a failed operation.
                return
    elif outcome.status == BriefOutcomeStatus.FAILED:
        report = FailureReport(
            scope=FailureScope.REANALYSIS,
            job_id=pipeline.job_id,
            generation=pipeline.generation,
            failure=outcome.failure or explain_failure("Reprocessing failed"),
            reanalysis=pipeline.reanalysis,
        )
        yield context.call_activity_with_retry(
            "RecordPipelineFailure", PERSISTENCE_RETRY, report.to_dict()
        )


def poll_source_extraction(context: df.DurableOrchestrationContext):
    """Poll one source with progressive backoff and bounded history via continue_as_new."""
    poll = SourcePollInput.from_dict(context.get_input())
    ticks_in_segment = 0

    while True:
        try:
            raw_result = yield context.call_activity_with_retry(
                "ExtractSourceText", SPEECH_RETRY, poll.to_dict()
            )
            result = SourceStepResult.from_dict(raw_result)
            status = result.status
        except Exception:
            report = FailureReport(
                scope=FailureScope.SOURCE,
                job_id=poll.job_id,
                generation=poll.generation,
                source_id=poll.source_id,
            )
            status = yield context.call_activity_with_retry(
                "RecordPipelineFailure", PERSISTENCE_RETRY, report.to_dict()
            )

        if status != SourceOutcome.WAITING:
            return status

        delay = poll_delay_for_attempt(poll.poll_attempt)
        yield context.create_timer(context.current_utc_datetime + delay)
        poll = poll.next_attempt()
        ticks_in_segment += 1

        if ticks_in_segment >= POLL_CONTINUE_AS_NEW_THRESHOLD:
            context.continue_as_new(poll.to_dict())
            return None


def register_orchestrators(blueprint: df.Blueprint) -> None:
    """Register replayable orchestrator generators on the Durable blueprint."""
    blueprint.function_name("RunJobPipeline")(
        blueprint.orchestration_trigger(context_name="context")(run_job_pipeline)
    )
    blueprint.function_name("PollSourceExtraction")(
        blueprint.orchestration_trigger(context_name="context")(poll_source_extraction)
    )
