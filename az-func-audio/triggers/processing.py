"""Dispatch accepted uploads using the workflow recorded on their job."""

import asyncio

import azure.durable_functions as df
import azure.functions as func

from core.failure_reason import explain_failure
from core.logging import function_invocation_logs
from core.telemetry import capture_exception, invocation_context
from jobs.file_progress import FileProgress
from jobs.job_records import ProcessingClaimLost
from jobs.process_upload import decode_processing_command, prepare_upload_run
import worker_dependencies

blueprint = df.Blueprint()


async def dispatch_upload(body, client, records):
    command = decode_processing_command(body)
    run = await asyncio.to_thread(prepare_upload_run, records, command)
    if not run:
        return
    instance_id = f'{run["job_id"]}-{run["generation"]}'
    existing = await client.get_status(instance_id)
    if not existing:
        await client.start_new("AnalyseUploadedFilesV1", instance_id, run)
    elif existing.runtime_status in {
        df.OrchestrationRuntimeStatus.Failed,
        df.OrchestrationRuntimeStatus.Terminated,
        df.OrchestrationRuntimeStatus.Completed,
    }:
        # A lost final checkpoint must leave a recoverable job rather than a perpetual spinner.
        try:
            await asyncio.to_thread(
                FileProgress(records, run).fail_run, explain_failure(TimeoutError())
            )
        except ProcessingClaimLost:
            pass


@blueprint.function_name(name="ProcessAcceptedRecording")
@blueprint.queue_trigger(
    arg_name="message", queue_name="recording-processing", connection="audio"
)
@blueprint.durable_client_input(client_name="client")
async def process_accepted_recording(
    message: func.QueueMessage, client, context: func.Context
):
    with function_invocation_logs("ProcessAcceptedRecording"), invocation_context(
        context
    ):
        try:
            records = await asyncio.to_thread(worker_dependencies.get_job_records)
            await dispatch_upload(message.get_body(), client, records)
        except Exception as exc:
            capture_exception(exc)
            raise RuntimeError("Accepted upload processing failed") from None
