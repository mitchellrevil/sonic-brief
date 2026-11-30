"""Queue entry points that admit upload and reanalysis commands into RunJobPipeline."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Tuple

import azure.durable_functions as df
import azure.functions as func

from container import container
from core.contracts import JobPipelineInput, PipelineMode, ReanalysisOptions
from core.errors import ClaimLostError, explain_failure
from core.logging import get_logger
from core.observability import observed_invocation, raise_sanitized_failure
from services.brief_generator import emit_reanalysis_outcome
from storage.job_store import JobStore, decode_upload_command

logger = get_logger(__name__)

UPLOAD_QUEUE_NAME = "recording-processing"
REANALYSIS_QUEUE_NAME = "analysis-reprocess"
MAX_REANALYSIS_DEQUEUE_COUNT = 2
ACTIVE_DURABLE_STATUSES = frozenset(
    {
        df.OrchestrationRuntimeStatus.Running,
        df.OrchestrationRuntimeStatus.Pending,
        df.OrchestrationRuntimeStatus.ContinuedAsNew,
    }
)

blueprint = df.Blueprint()


def decode_reanalysis_command(body: bytes | str) -> Tuple[str, ReanalysisOptions]:
    """Validate a queued reanalysis message and return (job_id, ReanalysisOptions)."""
    try:
        raw = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Reprocess queue message must contain valid JSON") from exc

    if not isinstance(payload, dict):
        raise ValueError("Reprocess queue message must be a JSON object")

    operation_id = payload.get("operation_id")
    job_id = payload.get("job_id")
    if not isinstance(operation_id, str) or not operation_id:
        raise ValueError("Reprocess queue message requires operation_id")
    if not isinstance(job_id, str) or not job_id:
        raise ValueError("Reprocess queue message requires job_id")

    correlation_id = payload.get("correlation_id") or operation_id
    if not isinstance(correlation_id, str):
        raise ValueError("Reprocess queue message correlation_id must be a string")

    return job_id, ReanalysisOptions.from_dict(payload)


async def dispatch_upload(body: bytes | str, client: Any, job_store: JobStore) -> None:
    """Admit an accepted upload command into RunJobPipeline."""
    command = decode_upload_command(body)
    pipeline_input = await asyncio.to_thread(job_store.prepare_upload_run, command)
    if pipeline_input is None:
        return

    instance_id = f"{pipeline_input.job_id}-{pipeline_input.generation}"
    existing = await client.get_status(instance_id)
    if not existing:
        await client.start_new("RunJobPipeline", instance_id, pipeline_input.to_dict())
    elif existing.runtime_status in {
        df.OrchestrationRuntimeStatus.Failed,
        df.OrchestrationRuntimeStatus.Terminated,
        df.OrchestrationRuntimeStatus.Completed,
    }:
        # A lost final checkpoint must leave a recoverable job rather than a perpetual spinner.
        try:
            await asyncio.to_thread(
                job_store.fail_initial_run,
                pipeline_input.job_id,
                pipeline_input.generation,
                explain_failure(TimeoutError()),
            )
        except ClaimLostError:
            pass


async def dispatch_reanalysis(
    body: bytes | str,
    client: Any,
    job_store: JobStore,
    *,
    dequeue_count: int = 1,
) -> None:
    """Claim a queued reanalysis operation and start RunJobPipeline in reanalysis mode."""
    job_id, options = decode_reanalysis_command(body)
    claimed = await asyncio.to_thread(
        job_store.claim_reanalysis_operation, options.operation_id, dequeue_count
    )
    if claimed is None:
        logger.info(
            "reprocess_queue.duplicate_skipped",
            operation_id=options.operation_id,
            dequeue_count=dequeue_count,
        )
        return

    instance_id = f"reanalysis-{options.operation_id}"
    pipeline_input = JobPipelineInput(
        mode=PipelineMode.REANALYSIS,
        job_id=job_id,
        generation=options.operation_id,
        reanalysis=options,
    )
    try:
        existing = await client.get_status(instance_id)
    except Exception as exc:
        await _handle_reanalysis_dispatch_error(
            job_store,
            job_id=job_id,
            options=options,
            dequeue_count=dequeue_count,
            error=str(exc) or "Could not query orchestration status",
        )
        raise

    if not existing:
        try:
            await client.start_new("RunJobPipeline", instance_id, pipeline_input.to_dict())
        except Exception as exc:
            # Durable may have accepted start_new before the HTTP response was lost.
            if await _durable_instance_exists(client, instance_id):
                logger.warning(
                    "reprocess_queue.start_confirmed_after_error",
                    operation_id=options.operation_id,
                    job_id=job_id,
                )
                return
            await _handle_reanalysis_dispatch_error(
                job_store,
                job_id=job_id,
                options=options,
                dequeue_count=dequeue_count,
                error=str(exc) or "Could not start reanalysis workflow",
            )
            raise
        return

    if existing.runtime_status in ACTIVE_DURABLE_STATUSES:
        return

    if existing.runtime_status == df.OrchestrationRuntimeStatus.Completed:
        # Preserve an already-committed brief; only settle if the operation never succeeded.
        operation = await asyncio.to_thread(
            job_store.get_reanalysis_operation, options.operation_id
        )
        if isinstance(operation, dict) and operation.get("status") == "succeeded":
            await asyncio.to_thread(
                job_store.release_reanalysis_lock, job_id, options.operation_id
            )
            return
        await _fail_reanalysis_operation(
            job_store,
            job_id=job_id,
            options=options,
            error="Reprocessing workflow finished without recording completion",
        )
        return

    if existing.runtime_status in {
        df.OrchestrationRuntimeStatus.Failed,
        df.OrchestrationRuntimeStatus.Terminated,
    }:
        await _fail_reanalysis_operation(
            job_store,
            job_id=job_id,
            options=options,
            error="Reprocessing workflow terminated unexpectedly",
        )


async def _durable_instance_exists(client: Any, instance_id: str) -> bool:
    """Probe Durable status once after an uncertain start_new failure."""
    try:
        status = await client.get_status(instance_id)
    except Exception:
        return False
    return bool(
        status
        and status.runtime_status
        in (ACTIVE_DURABLE_STATUSES | {df.OrchestrationRuntimeStatus.Completed})
    )


async def _handle_reanalysis_dispatch_error(
    job_store: JobStore,
    *,
    job_id: str,
    options: ReanalysisOptions,
    dequeue_count: int,
    error: str,
) -> None:
    if dequeue_count < MAX_REANALYSIS_DEQUEUE_COUNT:
        await asyncio.to_thread(
            job_store.mark_reanalysis_retrying, options.operation_id, error
        )
        logger.warning(
            "reprocess_queue.retry_scheduled",
            operation_id=options.operation_id,
            dequeue_count=dequeue_count,
            error=error,
        )
        return

    await _fail_reanalysis_operation(
        job_store, job_id=job_id, options=options, error=error
    )
    logger.error(
        "reprocess_queue.failed",
        operation_id=options.operation_id,
        dequeue_count=dequeue_count,
        error=error,
    )


async def _fail_reanalysis_operation(
    job_store: JobStore,
    *,
    job_id: str,
    options: ReanalysisOptions,
    error: str,
) -> None:
    operation = await asyncio.to_thread(
        job_store.mark_reanalysis_failed, options.operation_id, error
    )
    await asyncio.to_thread(
        job_store.release_reanalysis_lock, job_id, options.operation_id
    )
    if not (isinstance(operation, dict) and operation.get("status") == "succeeded"):
        emit_reanalysis_outcome(options, job_id=job_id, stage="failed")


@blueprint.function_name(name="StartJobProcessing")
@blueprint.queue_trigger(
    arg_name="message", queue_name=UPLOAD_QUEUE_NAME, connection="audio"
)
@blueprint.durable_client_input(client_name="client")
async def start_job_processing(
    message: func.QueueMessage, client: Any, context: func.Context
) -> None:
    with observed_invocation("StartJobProcessing", context=context):
        try:
            job_store = await asyncio.to_thread(lambda: container.job_store)
            await dispatch_upload(message.get_body(), client, job_store)
        except Exception as exc:
            raise_sanitized_failure(exc, "Accepted upload processing failed")


@blueprint.function_name(name="StartJobReanalysis")
@blueprint.queue_trigger(
    arg_name="message", queue_name=REANALYSIS_QUEUE_NAME, connection="audio"
)
@blueprint.durable_client_input(client_name="client")
async def start_job_reanalysis(
    message: func.QueueMessage, client: Any, context: func.Context = None
) -> None:
    with observed_invocation("StartJobReanalysis", context=context):
        try:
            dequeue_count = max(int(message.dequeue_count or 1), 1)
            job_store = await asyncio.to_thread(lambda: container.job_store)
            await dispatch_reanalysis(
                message.get_body(),
                client,
                job_store,
                dequeue_count=dequeue_count,
            )
        except Exception as exc:
            raise_sanitized_failure(exc, "Reprocessing invocation failed")
