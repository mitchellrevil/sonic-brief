"""Persist document admission and manual recovery on the existing job record."""

import copy
import uuid
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta

from ...core.errors.domain import (
    PermissionError,
    ResourceNotFoundError,
    ValidationError,
    ResourceNotReadyError,
)
from ...models.failure_reason import explain_failure, retry_available
from ...models.job_status import has_live_processing_claim
from ...utils.file_utils import FileUtils
from .job_service import invalidate_job_cache

UPLOAD_EXTENSIONS = FileUtils.UPLOAD_EXTENSIONS
MAX_DOCUMENTS = 10
MAX_DOCUMENT_MB = 25


def upload_limit_mb(filename):
    if FileUtils.get_extension(filename) in FileUtils.AUDIO_EXTENSIONS:
        return FileUtils.MAX_UPLOAD_BYTES // (1024 * 1024)
    return MAX_DOCUMENT_MB


def retries_used(document):
    return document.get("upload_retry_count", 0) + document.get("processing_retry_count", 0)


class DocumentJobService:
    def __init__(self, job_service):
        self.jobs = job_service
        self.repository = job_service.repository

    async def owned_job(self, job_id, user):
        job = await self.repository.get_by_id(job_id)
        if not job or job.get("deleted"):
            raise ResourceNotFoundError("Job", job_id)
        if job.get("user_id") != user["id"]:
            raise PermissionError("Only the owner can upload or retry this job.")
        expiry = self.repository._parse_expiry(job.get("expires_at"))
        if expiry and expiry <= datetime.now(UTC):
            raise ValidationError(
                "This job has expired. Upload the original files as a new job."
            )
        return job

    async def change(self, job_id, user, change, *, recovery=False):
        for _ in range(8):
            job = await self.owned_job(job_id, user)
            updated = copy.deepcopy(job)
            change(updated)
            if recovery:
                await self.repository.ensure_recovery_available(job_id)
            updated["updated_at"] = datetime.now(UTC).isoformat()
            if await self.repository.replace_if_unchanged(
                job_id, updated, expected_etag=job["_etag"]
            ):
                await invalidate_job_cache(job_id)
                return updated
        raise ResourceNotReadyError("The job changed. Refresh and try again.")

    async def create(self, user, filenames, metadata, sizes=None):
        if not 1 <= len(filenames) <= MAX_DOCUMENTS:
            raise ValidationError("Choose between 1 and 10 documents.")
        if sizes is not None and len(sizes) != len(filenames):
            raise ValidationError("Each document must have a matching file size.")
        documents = []
        for index, name in enumerate(filenames):
            name = FileUtils.sanitize_upload_filename(name)
            supported = FileUtils.get_extension(name) in UPLOAD_EXTENSIONS
            failure = None if supported else explain_failure("unsupported file")
            if sizes is not None and sizes[index] > upload_limit_mb(name) * 1024 * 1024:
                failure = explain_failure("file too large")
            elif sizes is not None and sizes[index] == 0:
                failure = explain_failure("empty file")
            documents.append(
                dict(
                    id=str(uuid.uuid4()),
                    source_id=f"D{index + 1}",
                    file_name=name,
                    status="upload_failed" if failure else "pending",
                    upload_retry_count=0,
                    processing_retry_count=0,
                    failure=failure,
                )
            )
        job = dict(
            id=str(uuid.uuid4()),
            type="job",
            user_id=user["id"],
            user_email=user.get("email"),
            created_at=datetime.now(UTC).isoformat(),
            status="uploaded",
            document_draft=True,
            processing_workflow="mixed_files_v1",
            file_name=f"{len(documents)} documents",
            documents=documents,
            **metadata,
        )
        return await self.repository.create(job)

    @staticmethod
    def document(job, document_id):
        for document in job.get("documents", []):
            if document["id"] == document_id:
                return document
        raise ResourceNotFoundError("Document", document_id)

    async def complete_upload(
        self,
        job_id,
        document_id,
        user,
        name: str,
        source_blob_url: str,
        validated_file: AbstractAsyncContextManager[tuple[str, int, dict[str, float]]],
        *,
        retry: bool = False,
    ):
        token = str(uuid.uuid4())
        completion_id = str(uuid.uuid5(uuid.NAMESPACE_URL, source_blob_url))
        job = await self.owned_job(job_id, user)
        if self.document(job, document_id).get("upload_completion_id") == completion_id:
            return job

        def reserve(job):
            if not job.get("document_draft"):
                raise ValidationError("Processing has already started.")
            doc = self.document(job, document_id)
            if doc["status"] == "uploading":
                started = datetime.fromisoformat(doc["upload_started_at"])
                if started > datetime.now(UTC) - timedelta(minutes=10):
                    raise ResourceNotReadyError(
                        "This file is still uploading. Refresh to check its progress."
                    )
                doc.update(
                    status="upload_failed",
                    failure=explain_failure("connection timeout"),
                )
            if retry:
                if doc["status"] != "upload_failed" or not retry_available(
                    doc.get("failure"), retries_used(doc)
                ):
                    raise ValidationError(
                        "This file cannot be retried again. Remove it or contact support."
                    )
                doc["upload_retry_count"] = 1
            elif doc["status"] != "pending":
                raise ValidationError("Refresh to check this file before continuing.")
            doc.update(
                status="uploading",
                upload_token=token,
                upload_started_at=datetime.now(UTC).isoformat(),
                failure=None,
            )

        reserved = await self.change(job_id, user, reserve)
        result = {}
        try:
            doc = self.document(reserved, document_id)
            if (
                name != doc["file_name"]
                or FileUtils.get_extension(name) not in UPLOAD_EXTENSIONS
            ):
                raise ValidationError(
                    "Invalid file: select the same supported document."
                )
            async with validated_file as (path, file_size, duration_metadata):
                blob_url = await self.jobs.storage.upload_file(
                    path, name, stable_blob_name=f"{job_id}/{document_id}/{token}/{name}",
                )
            result = dict(
                status="uploaded",
                file_path=blob_url,
                file_size_bytes=file_size,
                **duration_metadata,
                upload_completion_id=completion_id,
                failure=None,
            )
        except Exception as exc:
            result = dict(status="upload_failed", failure=explain_failure(exc))

        def finish(job):
            doc = self.document(job, document_id)
            if doc.get("upload_token") != token or not job.get("document_draft"):
                raise ResourceNotReadyError("The upload changed. Refresh the job.")
            doc.update(result)
            doc.pop("upload_token", None)

        try:
            return await self.change(job_id, user, finish)
        except (ResourceNotReadyError, ResourceNotFoundError, ValidationError):
            if result.get("file_path"):
                await self.jobs.storage.delete_blob(result["file_path"])
            raise

    async def settle_interrupted_uploads(self, job_id, user):
        def settle(job):
            if not job.get("document_draft"):
                return
            for doc in job.get("documents", []):
                if doc["status"] == "uploading" and datetime.fromisoformat(
                    doc["upload_started_at"]
                ) <= datetime.now(UTC) - timedelta(minutes=10):
                    doc.update(
                        status="upload_failed",
                        failure=explain_failure("connection timeout"),
                    )
                    doc.pop("upload_token", None)

        return await self.change(job_id, user, settle)

    async def remove(self, job_id, document_id, user):
        def remove(job):
            if not job.get("document_draft"):
                raise ValidationError("Processing has already started.")
            doc = self.document(job, document_id)
            if doc["status"] not in {"pending", "upload_failed"}:
                raise ValidationError("Only a pending or failed upload can be removed.")
            doc["status"] = "removed"

        return await self.change(job_id, user, remove)

    async def start(self, job_id, user):
        def start(job):
            if not job.get("document_draft"):
                if job.get("status") == "queued":
                    return  # Completion replay republishes the same command.
                raise ValidationError("Processing has already started.")
            documents = job["documents"]
            if any(d["status"] == "uploading" for d in documents):
                raise ValidationError("Wait for the current upload to finish.")
            ready = [d for d in documents if d["status"] == "uploaded"]
            if not ready:
                raise ValidationError(
                    "Upload at least one document successfully before continuing."
                )
            job.update(
                document_draft=False,
                status="queued",
                file_path=ready[0]["file_path"],
                processing_generation=str(uuid.uuid4()),
            )

        job = await self.change(job_id, user, start)
        await self.jobs._queue_processing(job)
        return job

    async def retry(self, job_id, user, document_id=None):
        def retry(job):
            if (
                has_live_processing_claim(job)
                or job.get("analysis_in_progress")
                or job.get("active_operation_id")
                or job.get("active_reprocess_operation_id")
            ):
                raise ResourceNotReadyError(
                    "Processing is still active. Wait until it finishes."
                )
            if job.get("status") not in {"completed", "failed", "error"}:
                raise ValidationError("Wait for processing to finish before retrying.")
            if document_id:
                doc = self.document(job, document_id)
                if doc["status"] != "processing_failed" or not retry_available(
                    doc.get("failure"), retries_used(doc)
                ):
                    raise ValidationError("This document cannot be retried again.")
                if doc.pop("speech_terminal_failure", False):
                    for field in ("speech_submission_started", "speech_job_id", "speech_started_at"):
                        doc.pop(field, None)
                doc.update(status="uploaded", processing_retry_count=1, failure=None)
            else:
                failure = job.get("failure") or explain_failure(
                    job.get("error_message", "")
                )
                if (
                    job.get("status") not in {"failed", "error"}
                    or not job.get("file_path")
                    or not retry_available(failure, job.get("manual_retry_count", 0))
                ):
                    raise ValidationError(
                        "This job cannot be safely retried. Contact support with the job ID."
                    )
                job["manual_retry_count"] = 1
            job.update(
                status="queued",
                failure=None,
                error_message=None,
                processing_generation=str(uuid.uuid4()),
            )

        job = await self.change(job_id, user, retry, recovery=True)
        await self.jobs._queue_processing(job)
        return job
