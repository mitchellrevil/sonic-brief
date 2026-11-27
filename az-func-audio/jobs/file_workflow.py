"""Version one of the uploaded-file workflow. Durable history contains IDs and outcomes."""

import asyncio
from datetime import timedelta

import azure.durable_functions as df

from core.failure_reason import explain_failure
from jobs.file_progress import FileProgress
from jobs.job_records import ProcessingClaimLost
import worker_dependencies

blueprint = df.Blueprint()
MAX_ACTIVE_FILES = 2
POLL_INTERVAL = timedelta(seconds=30)
PERSISTENCE_RETRY = df.RetryOptions(
    first_retry_interval_in_milliseconds=5000, max_number_of_attempts=3
)


def analyse_uploaded_files(context):
    run = context.get_input()
    try:
        files = yield context.call_activity_with_retry(
            "ListPendingFiles", PERSISTENCE_RETRY, run
        )
        if files is None:
            return
        pending = iter(files)
        active = []
        while True:
            while len(active) < MAX_ACTIVE_FILES:
                file_id = next(pending, None)
                if file_id is None:
                    break
                active.append(
                    context.call_sub_orchestrator(
                        "WaitForFileTextV1", {**run, "document_id": file_id}
                    )
                )
            if not active:
                break
            finished = yield context.task_any(list(active))
            active.remove(finished)
            # task_any returns the winning task even when it failed.
            if isinstance(finished.result, Exception):
                raise RuntimeError("Could not persist the file outcome")

        evidence = yield context.call_activity_with_retry(
            "CollectFileEvidence", PERSISTENCE_RETRY, run
        )
        if not evidence:
            return
        parts = evidence["parts"]
        while len(parts) > 1:
            summaries = []
            groups = [parts[i : i + 2] for i in range(0, len(parts), 2)]
            for i in range(0, len(groups), MAX_ACTIVE_FILES):
                tasks = [
                    context.call_activity(
                        "SummariseFileEvidence", {**run, "parts": group}
                    )
                    for group in groups[i : i + MAX_ACTIVE_FILES]
                ]
                summaries.extend((yield context.task_all(tasks)))
            parts = summaries
        yield context.call_activity(
            "PublishFileAnalysis",
            {**run, "transcript": evidence["transcript"], "evidence": parts[0]},
        )
    except Exception:
        yield context.call_activity_with_retry(
            "RecordFileWorkflowFailure", PERSISTENCE_RETRY, run
        )


def wait_for_file_text(context):
    file = context.get_input()
    while True:
        try:
            status = yield context.call_activity_with_retry(
                "PrepareFileText", PERSISTENCE_RETRY, file
            )
        except Exception:
            status = yield context.call_activity_with_retry(
                "RecordFileInterruption", PERSISTENCE_RETRY, file
            )
        if status != "waiting":
            return status
        yield context.create_timer(context.current_utc_datetime + POLL_INTERVAL)


# Register the replayable generators separately so their scheduling can be exercised directly.
blueprint.function_name("AnalyseUploadedFilesV1")(
    blueprint.orchestration_trigger(context_name="context")(analyse_uploaded_files)
)
blueprint.function_name("WaitForFileTextV1")(
    blueprint.orchestration_trigger(context_name="context")(wait_for_file_text)
)


@blueprint.function_name("ListPendingFiles")
@blueprint.activity_trigger(input_name="run")
def list_pending_files(run):
    try:
        return FileProgress(
            worker_dependencies.get_job_records(), run
        ).files_to_prepare()
    except ProcessingClaimLost:
        return None
    except Exception:
        raise RuntimeError("Could not list the files") from None


@blueprint.function_name("PrepareFileText")
@blueprint.activity_trigger(input_name="run")
def prepare_file_text(run):
    try:
        return worker_dependencies.build_file_preparation().prepare_file_text(run)
    except Exception:
        raise RuntimeError("Could not checkpoint file preparation") from None


@blueprint.function_name("RecordFileInterruption")
@blueprint.activity_trigger(input_name="run")
def record_file_interruption(run):
    try:
        return FileProgress(
            worker_dependencies.get_job_records(), run
        ).record_interruption()
    except ProcessingClaimLost:
        return "cancelled"
    except Exception:
        raise RuntimeError("Could not record the interrupted file") from None


@blueprint.function_name("CollectFileEvidence")
@blueprint.activity_trigger(input_name="run")
def collect_file_evidence(run):
    try:
        return worker_dependencies.build_combined_analysis(run).collect()
    except ProcessingClaimLost:
        return None
    except Exception:
        raise RuntimeError("Could not collect the saved text") from None


@blueprint.function_name("SummariseFileEvidence")
@blueprint.activity_trigger(input_name="run")
def summarise_file_evidence(run):
    try:
        return worker_dependencies.build_combined_analysis(run).summarise(run["parts"])
    except Exception:
        raise RuntimeError("Could not summarise the saved evidence") from None


@blueprint.function_name("PublishFileAnalysis")
@blueprint.activity_trigger(input_name="run")
def publish_file_analysis(run):
    try:
        combined = worker_dependencies.build_combined_analysis(run)
        asyncio.run(combined.publish(run["transcript"], run["evidence"]))
    except ProcessingClaimLost:
        return
    except Exception as exc:
        try:
            FileProgress(worker_dependencies.get_job_records(), run).fail_run(
                explain_failure(exc)
            )
        except ProcessingClaimLost:
            return
        except Exception:
            raise RuntimeError("Could not record the analysis outcome") from None


@blueprint.function_name("RecordFileWorkflowFailure")
@blueprint.activity_trigger(input_name="run")
def record_file_workflow_failure(run):
    try:
        FileProgress(worker_dependencies.get_job_records(), run).fail_run(
            explain_failure("temporary connection failure")
        )
    except ProcessingClaimLost:
        return
    except Exception:
        raise RuntimeError("Could not record the workflow outcome") from None
