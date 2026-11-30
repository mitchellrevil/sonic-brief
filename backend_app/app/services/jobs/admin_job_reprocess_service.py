from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Dict
import uuid

from azure.core.exceptions import AzureError

from ...core.errors.domain import ApplicationError, ErrorCode, ResourceNotFoundError, ValidationError
from ...core.logging import get_logger
from ...core.telemetry import trace_metadata, emit_feature
from ...models.job_status import IN_PROGRESS_STATUSES, has_live_processing_claim
from ...repositories.jobs import JobRepository
from ..storage.blob_service import StorageService
from .processing_queue import initialise_single_file_run, processing_command
from .reprocess_queue import ReprocessCommandPublisher, ReprocessQueueError

logger = get_logger(__name__)

ADMIN_REPROCESS_ERRORS = (AzureError, RuntimeError, OSError, ValueError, TypeError)


class AdminJobReprocessService:
    """Owns admin blob reset workflow for job reprocessing."""

    def __init__(
        self,
        storage_service: StorageService,
        job_repository: JobRepository,
        command_publisher: ReprocessCommandPublisher | None = None,
    ):
        self.repository = job_repository
        self.storage = storage_service
        self.command_publisher = command_publisher

    async def reprocess_blob(self, job_id: str, current_user: Dict[str, Any]) -> Dict[str, Any]:
        correlation_id = str(uuid.uuid4())
        user_id = current_user.get("id") if isinstance(current_user, dict) else current_user

        logger.info(
            "admin_job_reprocess_started",
            job_id=job_id,
            user_id=user_id,
            correlation_id=correlation_id,
        )

        job = await self.repository.get_by_id(job_id)
        if not job:
            logger.warning(
                "admin_job_reprocess_job_missing",
                job_id=job_id,
                correlation_id=correlation_id,
            )
            raise ResourceNotFoundError("job", job_id)

        sources = job.get("documents") or []
        if sources and (len(sources) != 1 or sources[0].get("id") != job_id):
            raise ValidationError("Use the source document recovery actions for this job.")

        if job.get("status") in IN_PROGRESS_STATUSES or has_live_processing_claim(job):
            raise self._recovery_conflict(
                job_id,
                "Job processing is already in progress.",
            )

        recovery = job.get("telemetry_recovery")
        is_retry = (
            job.get("status") in {"queued", "uploaded"}
            and isinstance(recovery, dict)
            and recovery.get("initiator") == "administrator_recovery"
            and recovery.get("operation_id") == job.get("reset_correlation_id")
        )

        if is_retry:
            return await self._publish_recovery(job, user_id, recovery)

        file_path = job.get("file_path")
        if not file_path:
            logger.warning(
                "admin_job_reprocess_file_path_missing",
                job_id=job_id,
                correlation_id=correlation_id,
            )
            raise ValidationError(
                "Job has no file_path (blob URL). Cannot reset blob for reprocessing.",
                field="file_path",
            )

        logger.info(
            "admin_job_reprocess_blob_download_started",
            job_id=job_id,
            file_path=file_path[:100],
            correlation_id=correlation_id,
        )
        try:
            blob_data = await self.storage.download_blob_bytes(file_path)
        except FileNotFoundError:
            logger.error(
                "admin_job_reprocess_blob_missing",
                exc_info=True,
                job_id=job_id,
                file_path=file_path[:100],
                correlation_id=correlation_id,
            )
            raise ValidationError("Original blob not found. Cannot reprocess.", field="file_path")
        except ADMIN_REPROCESS_ERRORS as exc:
            logger.error(
                "admin_job_reprocess_blob_download_failed",
                exc_info=True,
                job_id=job_id,
                correlation_id=correlation_id,
                error_type=type(exc).__name__,
            )
            raise ApplicationError(
                f"Failed to download blob: {str(exc)}",
                error_code=ErrorCode.EXTERNAL_SERVICE_ERROR,
                status_code=500,
                details={"job_id": job_id, "correlation_id": correlation_id},
            )

        file_name = job.get("file_name", "audio")
        logger.info(
            "admin_job_reprocess_blob_upload_started",
            job_id=job_id,
            file_name=file_name,
            correlation_id=correlation_id,
        )
        try:
            new_blob_url = await self.storage.upload_blob_bytes(file_name, blob_data)
        except ADMIN_REPROCESS_ERRORS as exc:
            logger.error(
                "admin_job_reprocess_blob_upload_failed",
                exc_info=True,
                job_id=job_id,
                correlation_id=correlation_id,
                error_type=type(exc).__name__,
            )
            raise ApplicationError(
                f"Failed to re-upload blob: {str(exc)}",
                error_code=ErrorCode.EXTERNAL_SERVICE_ERROR,
                status_code=500,
                details={"job_id": job_id, "correlation_id": correlation_id},
            )

        reset_timestamp = datetime.now(UTC).isoformat()

        job["status"] = "queued"
        job.pop("transcription_id", None)
        job.pop("analysis_evidence_path", None)
        job["file_name"] = file_name
        job["file_path"] = new_blob_url
        job["file_size_bytes"] = len(blob_data)
        initialise_single_file_run(job, correlation_id)
        job["transcription_file_path"] = None
        job["analysis_file_path"] = None
        job["analysis_attempts"] = []
        job["analysis_in_progress"] = False
        job["analysis_started_at"] = None
        job["analysis_completed_at"] = None
        job["error_message"] = None
        job["reset_at"] = reset_timestamp
        job["reset_by"] = user_id
        job["reset_correlation_id"] = correlation_id
        job.pop("processing_claim", None)
        job["telemetry_context"] = trace_metadata()
        recovery = {
            "operation_id": correlation_id,
            "user_id": user_id,
            "initiator": "administrator_recovery",
            "queue_status": "pending",
        }
        job["telemetry_recovery"] = recovery

        logger.info(
            "admin_job_reprocess_job_update_started",
            job_id=job_id,
            new_blob_url=new_blob_url[:100],
            correlation_id=correlation_id,
        )
        try:
            saved = await self.repository.replace_if_unchanged(
                job_id,
                job,
                expected_etag=job.get("_etag"),
            )
            if not saved:
                raise self._recovery_conflict(
                    job_id,
                    "Job changed while recovery was being prepared. Retry after checking its status.",
                )
            from .job_service import invalidate_job_cache

            await invalidate_job_cache(job_id)
        except ADMIN_REPROCESS_ERRORS as exc:
            logger.error(
                "admin_job_reprocess_job_update_failed",
                exc_info=True,
                job_id=job_id,
                correlation_id=correlation_id,
                error_type=type(exc).__name__,
            )
            raise ApplicationError(
                f"Failed to update job document: {str(exc)}",
                error_code=ErrorCode.INTERNAL_ERROR,
                status_code=500,
                details={"job_id": job_id, "correlation_id": correlation_id},
            )

        return await self._publish_recovery(job, user_id, recovery)

    async def _publish_recovery(
        self,
        job: Dict[str, Any],
        user_id: Any,
        recovery: Dict[str, Any],
    ) -> Dict[str, Any]:
        job_id = str(job["id"])
        correlation_id = str(recovery["operation_id"])
        try:
            if self.command_publisher is None:
                raise ReprocessQueueError("Initial processing queue is unavailable")
            await self.command_publisher.publish(processing_command(job))
        except ReprocessQueueError as exc:
            raise ApplicationError(
                "Job recovery could not be queued. Please retry.",
                error_code=ErrorCode.SERVICE_UNAVAILABLE,
                status_code=503,
                details={"job_id": job_id, "correlation_id": correlation_id},
            ) from exc

        # Record successful publication only if the worker has not claimed the
        # job in the meantime. A failed conditional update must never overwrite it.
        try:
            latest_job = await self.repository.get_by_id(job_id)
            if (
                latest_job
                and latest_job.get("status") in {"queued", "uploaded"}
                and not has_live_processing_claim(latest_job)
                and latest_job.get("reset_correlation_id") == correlation_id
            ):
                latest_recovery = dict(latest_job.get("telemetry_recovery") or {})
                latest_recovery["queue_status"] = "queued"
                latest_job["telemetry_recovery"] = latest_recovery
                await self.repository.replace_if_unchanged(
                    job_id,
                    latest_job,
                    expected_etag=latest_job.get("_etag"),
                )
        except ADMIN_REPROCESS_ERRORS:
            logger.warning(
                "admin_job_reprocess_queue_status_update_failed",
                job_id=job_id,
                correlation_id=correlation_id,
                exc_info=True,
            )

        from .job_service import invalidate_job_cache

        await invalidate_job_cache(job_id)
        logger.info(
            "admin_job_reprocess_completed",
            job_id=job_id,
            user_id=user_id,
            correlation_id=correlation_id,
        )
        emit_feature(
            "reprocessing",
            "succeeded",
            user_id=user_id,
            job_id=job_id,
            operation_id=correlation_id,
            milestone="queued",
            initiator="administrator_recovery",
        )
        return {
            "status": "success",
            "message": "Job reset and queued for reprocessing",
            "job_id": job_id,
            "blob_url": job["file_path"],
            "correlation_id": correlation_id,
        }

    @staticmethod
    def _recovery_conflict(job_id: str, message: str) -> ApplicationError:
        return ApplicationError(
            message,
            error_code=ErrorCode.RESOURCE_CONFLICT,
            status_code=409,
            details={"job_id": job_id},
        )
