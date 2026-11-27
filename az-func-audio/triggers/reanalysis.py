"""Analysis reprocessing queue binding."""

import azure.functions as func

from core.logging import function_invocation_logs
from core.telemetry import capture_exception, invocation_context
from core.telemetry import worker_span
from jobs.rerun_delivery import ReprocessCommand
import worker_dependencies

blueprint = func.Blueprint()

REPROCESS_QUEUE_NAME = "analysis-reprocess"


@blueprint.function_name(name="ReprocessAnalysisQueue")
@blueprint.queue_trigger(
    arg_name="message",
    queue_name=REPROCESS_QUEUE_NAME,
    connection="audio",
)
def reprocess_analysis_queue(
    message: func.QueueMessage, context: func.Context = None
) -> None:
    with function_invocation_logs("ReprocessAnalysisQueue"), invocation_context(
        context
    ):
        try:
            command = ReprocessCommand.from_message_body(message.get_body())
            dequeue_count = max(int(message.dequeue_count or 1), 1)
            with worker_span(
                "reprocessing.process",
                command.payload.get("telemetry_context"),
                job_id=command.payload.get("job_id"),
                operation_id=command.operation_id,
            ):
                worker_dependencies.build_rerun_delivery().process(
                    command, dequeue_count=dequeue_count
                )
        except Exception as exc:
            capture_exception(exc)
            raise RuntimeError("Reprocessing invocation failed") from None
