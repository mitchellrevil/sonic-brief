"""Prepare an accepted queue delivery for the Durable file workflow."""

import json
from datetime import UTC, datetime
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from core.failure_reason import SUBMISSION_UNCONFIRMED
from jobs.file_progress import CheckpointContention, MAX_CONCURRENT_UPDATE_ATTEMPTS
from transcripts.file_types import get_file_type


def decode_processing_command(body):
    command = json.loads(body)
    if not isinstance(command, dict) or command.get("schema_version") != 1:
        raise ValueError("Invalid initial processing command")
    if not isinstance(command.get("job_id"), str) or not command["job_id"].strip():
        raise ValueError("Initial processing command requires a job ID")
    return command


def single_source(job):
    """Use the accepted input and any transcription already saved for it."""
    path = job.get("file_path") or ""
    name = job.get("file_name") or unquote(PurePosixPath(urlsplit(path).path).name)
    source = {
        "id": job["id"],
        "source_id": "D1",
        "file_name": name,
        "file_path": path,
        "file_size_bytes": job.get("file_size_bytes"),
        "audio_duration_minutes": job.get("audio_duration_minutes"),
        "status": "uploaded",
        "upload_retry_count": 0,
        "processing_retry_count": job.get("manual_retry_count", 0),
    }
    if job.get("transcription_file_path"):
        source.update(status="processed", text_path=job["transcription_file_path"])
    elif job.get("transcription_id") and not job["transcription_id"].startswith(
        "fast_"
    ):
        source.update(
            speech_job_id=job["transcription_id"],
            speech_started_at=job.get("updated_at") or datetime.now(UTC).isoformat(),
        )
    elif job.get("transcription_id") or (
        job.get("status") == "transcribing"
        and get_file_type(PurePosixPath(name).suffix) == "audio"
    ):
        # An interrupted submission may already have incurred a Speech charge.
        source.update(status="processing_failed", failure=SUBMISSION_UNCONFIRMED.copy())
    return source


def prepare_upload_run(records, command):
    job_id = command["job_id"]
    # Initial commands already on the queue may contain only the job ID.
    generation = command.get("generation") or job_id
    for _ in range(MAX_CONCURRENT_UPDATE_ATTEMPTS):
        job = records.get_job_by_id(job_id)
        if (
            not job
            or job.get("type") != "job"
            or job.get("deleted")
            or job.get("document_draft")
            or job.get("status")
            not in {"queued", "uploaded", "transcribing", "transcribed", "analysing"}
        ):
            return None
        if (job.get("processing_generation") or job_id) != generation:
            return None
        if job.get("processing_finished_generation") == generation:
            return None
        if not job.get("processing_workflow") and job.get("status") == "analysing" and job.get("analysis_file_path"):
            # A saved analysis on an unversioned job can already be undergoing an explicit rerun.
            return None
        expiry = records.parse_expiry(job.get("expires_at"))
        if expiry and expiry <= datetime.now(UTC):
            return None
        if job.get("processing_workflow") not in (None, "mixed_files_v1"):
            raise ValueError("Unsupported upload workflow version")
        run = {"job_id": job_id, "generation": generation}
        if (
            job.get("processing_workflow")
            and job.get("documents")
            and job.get("processing_generation")
        ):
            return run
        claim = job.get("processing_claim") or {}
        claim_expiry = records.parse_expiry(claim.get("expires_at"))
        if claim_expiry and claim_expiry > datetime.now(UTC):
            return None
        updated = dict(
            job,
            documents=job.get("documents") or [single_source(job)],
            processing_workflow="mixed_files_v1",
            processing_generation=generation,
        )
        updated.pop("processing_claim", None)
        if records.replace_if_current(updated) is not None:
            return run
    raise CheckpointContention("The accepted job changed while preparing its files")
