from typing import Dict, Any, Optional
from datetime import UTC, datetime
import asyncio
import uuid
from azure.core.exceptions import AzureError

from ...core.config import DatabaseError
from ...core.logging import get_logger
from ...models.job_status import IN_PROGRESS_STATUSES, has_live_processing_claim
from .processing_queue import processing_command
from ...repositories.jobs import JobRepository
from .job_service import JobService

logger = get_logger(__name__)

JOB_MANAGEMENT_ERRORS = (AzureError, RuntimeError, OSError, ValueError, TypeError)


class JobManagementService:
    def __init__(
        self,
        job_service: JobService,
        job_repository: JobRepository,
        storage_service,
    ):
        self.repository = job_repository
        self.job_service = job_service
        self.storage_service = storage_service

    @staticmethod
    def _artifact_paths(job):
        paths = [job.get(field) for field in ("file_path", "transcription_file_path", "analysis_file_path", "analysis_evidence_path")]
        paths.extend(job.get("processing_artifact_paths") or [])
        for document in job.get("documents") or []:
            paths.extend((document.get("file_path"), document.get("text_path")))
        for attempt in job.get("analysis_attempts") or []:
            if isinstance(attempt, dict):
                paths.append(attempt.get("analysis_file_path"))
        return list(dict.fromkeys(path for path in paths if isinstance(path, str) and path))

    async def _invalidate_cache(self, job_id: str) -> None:
        from .job_service import invalidate_job_cache
        try:
            await invalidate_job_cache(job_id)
        except JOB_MANAGEMENT_ERRORS:
            logger.debug("job_cache_invalidation_failed", job_id=job_id, exc_info=True)

    async def soft_delete_job(self, job_id: str, user_id: str, is_admin: bool = False) -> Dict[str, Any]:
        try:
            for _ in range(4):
                current = await self.repository.get_by_id(job_id)
                if not current:
                    return {"status": "error", "message": "Job not found"}
                if not is_admin and current.get("user_id") != user_id:
                    return {"status": "error", "message": "Access denied: not job owner"}
                if current.get("deleted"):
                    return {"status": "error", "message": "Job is already deleted"}
                job = dict(current)
                job.update(deleted=True, deleted_at=datetime.now(UTC).isoformat(), deleted_by=user_id)
                if await self.repository.replace_if_unchanged(job_id, job, expected_etag=current.get("_etag")):
                    await self._invalidate_cache(job_id)
                    return {"status": "success", "message": "Job deleted successfully", "job_id": job_id, "deleted_at": job["deleted_at"]}
            return {"status": "error", "message": "Recording changed; please retry deletion"}
        except (DatabaseError, *JOB_MANAGEMENT_ERRORS):
            logger.exception("job_soft_delete_failed", job_id=job_id)
            return {"status": "error", "message": "Unable to delete recording"}

    async def restore_job(self, job_id: str, user_id: str, is_admin: bool = False) -> Dict[str, Any]:
        try:
            for _ in range(4):
                current = await self.repository.get_by_id(job_id)
                if not current:
                    return {"status": "error", "message": "Job not found"}
                if not is_admin and current.get("user_id") != user_id:
                    return {"status": "error", "message": "Access denied: not job owner"}
                if current.get("purge_started"):
                    return {"status": "error", "message": "Permanent deletion has already started"}
                resume_token = current.get("processing_resume_pending")
                job = dict(current)
                if not current.get("deleted"):
                    if not resume_token:
                        if current.get("restored_at"):
                            return {"status": "success", "message": "Job restored successfully", "job_id": job_id, "restored_at": current["restored_at"]}
                        return {"status": "error", "message": "Job is not deleted"}
                    break
                job.update(deleted=False, restored_at=datetime.now(UTC).isoformat(), restored_by=user_id)
                job.pop("deleted_at", None)
                job.pop("deleted_by", None)
                if job.get("status") in {"queued", "uploaded", "transcribing", "transcribed", "analysing"}:
                    # Revoke the cancelled worker before publishing its replacement.
                    # Its writes and eventual release remain token-fenced.
                    job.pop("processing_claim", None)
                    resume_token = str(uuid.uuid4())
                    job["processing_resume_pending"] = resume_token
                    job["processing_generation"] = resume_token
                    for document in job.get("documents", []):
                        document.pop("activity_claim", None)
                else:
                    job.pop("processing_resume_pending", None)
                    resume_token = None
                if await self.repository.replace_if_unchanged(job_id, job, expected_etag=current.get("_etag")):
                    await self._invalidate_cache(job_id)
                    break
            else:
                return {"status": "error", "message": "Recording changed; please retry restore"}

            if resume_token:
                publisher = self.job_service.command_publisher
                if publisher is None:
                    raise RuntimeError("Initial processing queue is unavailable")
                await publisher.publish(processing_command(job))
                # A failed/contended acknowledgement leaves a durable retry marker.
                # Repeated publication is safe through the worker claim fence.
                for _ in range(4):
                    latest = await self.repository.get_by_id(job_id)
                    if not latest or latest.get("processing_resume_pending") != resume_token:
                        break
                    updated = dict(latest)
                    updated.pop("processing_resume_pending", None)
                    if await self.repository.replace_if_unchanged(job_id, updated, expected_etag=latest.get("_etag")):
                        break
            return {"status": "success", "message": "Job restored successfully", "job_id": job_id, "restored_at": job.get("restored_at")}
        except (DatabaseError, *JOB_MANAGEMENT_ERRORS):
            logger.exception("job_restore_failed", job_id=job_id)
            return {"status": "error", "message": "Unable to resume recording; please retry restore"}

    async def permanent_delete_job(self, job_id: str, user_id: str, is_admin: bool = False) -> Dict[str, Any]:
        """
        Permanently delete a job from database and associated files (admin only).
        
        This performs a hard delete that:
        1. Verifies admin access
        2. Retrieves the job to get file paths
        3. Deletes associated blob storage files (audio, transcription, analysis)
        4. Removes the job document from Cosmos DB
        5. Invalidates caches
        
        Args:
            job_id: ID of the job to permanently delete
            user_id: ID of the user performing the deletion (must be admin)
            is_admin: Whether the user is an admin
            
        Returns:
            Dict containing permanent delete result with status and message
        """
        try:
            # Verify admin access
            if not is_admin:
                logger.warning(
                    "job_permanent_delete_denied_non_admin",
                    job_id=job_id,
                    user_id=user_id,
                )
                return {"status": "error", "message": "Access denied: admin privileges required"}
            
            # Get the job first to verify it exists and retrieve file paths
            job = await self.repository.get_by_id(job_id)
            if not job:
                logger.warning(
                    "job_permanent_delete_missing_job",
                    job_id=job_id,
                    user_id=user_id,
                )
                return {"status": "error", "message": "Job not found"}

            if job.get("status") in IN_PROGRESS_STATUSES or has_live_processing_claim(job):
                return {"status": "error", "message": "Processing is still active; retry deletion after it stops"}

            # Fence new queue claims before deleting artifacts. If a worker
            # claimed the observed version first, leave its files untouched.
            if not job.get("purge_started"):
                marked = await self.repository.replace_if_unchanged(
                    job_id, dict(job, deleted=True, purge_started=True), expected_etag=job.get("_etag")
                )
                if not marked:
                    return {"status": "error", "message": "Job changed; retry permanent deletion"}

            paths = self._artifact_paths(job)
            deletion_errors = []
            try:
                if job.get("file_path"):
                    # Reanalysis clones keep the same input. A soft-deleted clone is still restorable.
                    related = await self.repository.query(
                        "SELECT c.file_path, c.transcription_file_path, c.analysis_evidence_path, "
                        "c.analysis_file_path, c.documents, c.analysis_attempts, c.processing_artifact_paths "
                        "FROM c WHERE c.type = 'job' AND c.id != @id AND c.file_path = @input "
                        "AND (NOT IS_DEFINED(c.purge_started) OR c.purge_started != true)",
                        [{"name": "@id", "value": job_id}, {"name": "@input", "value": job["file_path"]}],
                    )
                    shared = {path for other in related for path in self._artifact_paths(other)}
                    paths = [path for path in paths if path not in shared]

                for path in paths:
                    try:
                        await self.storage_service.delete_blob(path)
                    except JOB_MANAGEMENT_ERRORS as exc:
                        deletion_errors.append(f"Failed to delete artifact: {exc}")
                        logger.warning("job_artifact_blob_delete_failed", job_id=job_id, exc_info=True)
            except ImportError as exc:
                deletion_errors.append(f"Storage service unavailable: {exc}")
                logger.warning(
                    "job_storage_service_unavailable",
                    job_id=job_id,
                    exc_info=True,
                )
            except JOB_MANAGEMENT_ERRORS as e:
                error_msg = f"Error accessing storage service: {str(e)}"
                deletion_errors.append(error_msg)
                logger.error(
                    "job_storage_service_access_failed",
                    exc_info=True,
                    job_id=job_id,
                    error_type=type(e).__name__,
                )

            if deletion_errors:
                logger.error(
                    "job_permanent_delete_cleanup_incomplete",
                    job_id=job_id,
                    failed_deletions=len(deletion_errors),
                )
                return {
                    "status": "error",
                    "message": "Artifact cleanup incomplete; retry permanent deletion",
                    "deletion_warnings": deletion_errors,
                }
            
            # Delete the job document from Cosmos DB
            deleted = await self.repository.delete(job_id)
            
            if not deleted:
                logger.error(
                    "job_permanent_delete_document_missing",
                    job_id=job_id,
                )
                return {"status": "error", "message": "Job document not found in database"}
            
            # Invalidate cache (non-critical, failures only logged)
            try:
                from .job_service import invalidate_job_cache
                await invalidate_job_cache(job_id)
            except JOB_MANAGEMENT_ERRORS as e:
                logger.debug(
                    "job_cache_invalidation_failed",
                    exc_info=True,
                    job_id=job_id,
                    error_type=type(e).__name__,
                )
            
            logger.info(
                "job_permanent_delete_completed",
                job_id=job_id,
                user_id=user_id,
                deleted_files=bool(paths),
                file_deletion_errors=len(deletion_errors),
            )
            
            # Build response message
            message = "Job permanently deleted"
            if deletion_errors:
                message += f" (with {len(deletion_errors)} file deletion warning(s))"
            
            return {
                "status": "success",
                "message": message,
                "job_id": job_id,
                "deleted_at": datetime.now(UTC).isoformat(),
                "deletion_warnings": deletion_errors if deletion_errors else None
            }
            
        except DatabaseError as e:
            logger.error(
                "job_permanent_delete_database_error",
                exc_info=True,
                job_id=job_id,
                user_id=user_id,
                error=str(e),
            )
            return {"status": "error", "message": "Database service unavailable"}
        except JOB_MANAGEMENT_ERRORS as e:
            logger.error(
                "job_permanent_delete_failed",
                exc_info=True,
                job_id=job_id,
                user_id=user_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return {"status": "error", "message": f"Unexpected error: {str(e)}"}

    async def get_deleted_jobs(self, user_id: str, limit: int = 50, offset: int = 0, is_admin: bool = False, filter_user_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Get all soft deleted jobs (admin only).

        Args:
            user_id: ID of the user requesting deleted jobs
            limit: maximum number of jobs to return
            offset: pagination offset
            is_admin: Whether the user is an admin
            filter_user_id: Optional user ID to filter jobs by owner

        Returns:
            Dict containing deleted_jobs list and total_count
        """
        try:
            if not is_admin:
                return {"status": "error", "message": "Access denied: admin privileges required", "deleted_jobs": [], "total_count": 0}

            # Build count query with optional user filter
            count_query = "SELECT VALUE COUNT(1) FROM c WHERE c.type = 'job' AND c.deleted = true"
            count_params = []
            if filter_user_id:
                count_query += " AND c.user_id = @filter_user_id"
                count_params.append({"name": "@filter_user_id", "value": filter_user_id})
            
            # Query for deleted jobs with database-level pagination and optional user filter
            query = f"""
            SELECT * FROM c
            WHERE c.type = 'job'
            AND c.deleted = true"""
            
            if filter_user_id:
                query += "\nAND c.user_id = @filter_user_id"
            
            query += """
            ORDER BY c.deleted_at DESC
            OFFSET @offset LIMIT @limit
            """

            async def fetch_count():
                items = await self.repository.query(count_query, count_params)
                return items[0] if items else 0

            async def fetch_items():
                return await self.repository.query(
                    query,
                    count_params + [{"name": "@offset", "value": offset}, {"name": "@limit", "value": limit}],
                )

            total, items = await asyncio.gather(fetch_count(), fetch_items())
            
            # Enrich deleted jobs with display names and file URLs
            enriched_jobs = await self.job_service.enrich_jobs_file_urls(items)

            return {"status": "success", "deleted_jobs": list(enriched_jobs), "total_count": total}

        except DatabaseError as e:
            logger.error(
                "deleted_jobs_database_error",
                user_id=user_id,
                filter_user_id=filter_user_id,
                error=str(e),
            )
            return {"status": "error", "message": "Database service unavailable", "deleted_jobs": [], "total_count": 0}
        except JOB_MANAGEMENT_ERRORS as e:
            logger.error(
                "deleted_jobs_fetch_failed",
                user_id=user_id,
                filter_user_id=filter_user_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return {"status": "error", "message": str(e), "deleted_jobs": [], "total_count": 0}

    async def get_my_jobs(self, user_id: str, limit: int = 100, offset: int = 0, include_deleted: bool = False) -> Dict[str, Any]:
        """
        Get only the jobs owned by the current user with pagination.
        
        Args:
            user_id: ID of the current user
            limit: Maximum number of jobs to return
            offset: Number of jobs to skip
            include_deleted: Whether to include soft-deleted jobs
            
        Returns:
            Dict with 'jobs' list and 'total_count'
        """
        try:
            # Build count query
            count_query = "SELECT VALUE COUNT(1) FROM c WHERE c.type = 'job' AND c.user_id = @user_id"
            if not include_deleted:
                count_query += " AND (NOT IS_DEFINED(c.deleted) OR c.deleted = false)"
            
            count_params = [{"name": "@user_id", "value": user_id}]
            
            # Build data query with pagination
            query = f"""
            SELECT * FROM c
            WHERE c.type = 'job'
            AND c.user_id = @user_id
            """
            if not include_deleted:
                query += " AND (NOT IS_DEFINED(c.deleted) OR c.deleted = false)"
            
            query += """
            ORDER BY c.created_at DESC
            OFFSET @offset LIMIT @limit
            """
            
            params = [{"name": "@user_id", "value": user_id}, {"name": "@offset", "value": int(offset)}, {"name": "@limit", "value": int(limit)}]
            
            async def fetch_count():
                items = await self.repository.query(count_query, count_params)
                return items[0] if items else 0

            async def fetch_jobs():
                return await self.repository.query(query, params)

            total, jobs = await asyncio.gather(fetch_count(), fetch_jobs())
            
            # Enrich jobs with display names and file URLs
            enriched_jobs = await self.job_service.enrich_jobs_file_urls(jobs)
            
            return {"jobs": list(enriched_jobs), "total_count": total, "status": "success"}
            
        except DatabaseError as e:
            logger.error(
                "user_jobs_database_error",
                user_id=user_id,
                include_deleted=include_deleted,
                error=str(e),
            )
            return {"jobs": [], "total_count": 0, "status": "error", "message": "Database service unavailable"}
        except JOB_MANAGEMENT_ERRORS as e:
            logger.error(
                "user_jobs_fetch_failed",
                user_id=user_id,
                include_deleted=include_deleted,
                error=str(e),
                error_type=type(e).__name__,
            )
            return {"jobs": [], "total_count": 0, "status": "error", "message": str(e)}

    async def trigger_analysis_processing(self, job_id: str, user_id: str, is_admin: bool = False) -> Dict[str, Any]:
        """
        Trigger analysis processing for text-only submissions.
        
        Args:
            job_id: ID of the job to process
            user_id: ID of the user requesting processing
            
        Returns:
            Dict containing processing status
        """
        try:
            # Get the job
            job = await self.repository.get_by_id(job_id)
            if not job:
                return {"status": "error", "message": "Job not found"}
            
            # Check if user has access to this job (admins bypass owner check)
            if not is_admin and job.get("user_id") != user_id:
                return {"status": "error", "message": "Access denied"}
            
            # Check if job has text content to analyze
            if not job.get("text_content") and not job.get("transcription_file_path"):
                return {"status": "error", "message": "No text content available for analysis"}
            
            # Update job status to indicate processing
            job["status"] = "processing_analysis"
            job["analysis_started_at"] = datetime.now(UTC).isoformat()
            
            await self.repository.replace(job_id, job)
            from .job_service import invalidate_job_cache

            await invalidate_job_cache(job_id)
            
            # Here you would typically trigger background analysis processing
            # For now, just return success status
            
            return {
                "status": "success",
                "message": "Analysis processing initiated",
                "job_id": job_id,
                "processing_started_at": job["analysis_started_at"]
            }
            
        except DatabaseError as e:
            logger.error(
                "job_analysis_trigger_database_error",
                job_id=job_id,
                user_id=user_id,
                error=str(e),
            )
            return {"status": "error", "message": "Database service unavailable"}
        except JOB_MANAGEMENT_ERRORS as e:
            logger.error(
                "job_analysis_trigger_failed",
                job_id=job_id,
                user_id=user_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return {"status": "error", "message": str(e)}

    async def get_all_jobs(self, limit: int = 100, offset: int = 0, include_deleted: bool = False, filter_user_id: Optional[str] = None, search: Optional[str] = None) -> Dict[str, Any]:
        """
        Retrieve all jobs across the system (admin access).

        Args:
            limit: Maximum number of jobs to return
            offset: Pagination offset
            include_deleted: Whether to include soft-deleted jobs
            filter_user_id: Optional user ID to filter jobs by owner

        Returns a dict with 'jobs' and 'total_count'.
        """
        try:
            # Build count query with optional user filter
            count_query = "SELECT VALUE COUNT(1) FROM c WHERE c.type = 'job'"
            if not include_deleted:
                count_query += " AND (NOT IS_DEFINED(c.deleted) OR c.deleted = false)"
            count_params = []
            if filter_user_id:
                count_query += " AND c.user_id = @filter_user_id"
                count_params.append({"name": "@filter_user_id", "value": filter_user_id})
            if search and search.strip():
                count_query += " AND (CONTAINS(c.id, @search, true) OR CONTAINS(c.displayname, @search, true) OR CONTAINS(c.display_name, @search, true) OR CONTAINS(c.file_name, @search, true) OR CONTAINS(c.filename, @search, true))"
                count_params.append({"name": "@search", "value": search.strip()})
            
            # Build optimized query with database-level pagination and optional user filter
            query = """
            SELECT * FROM c
            WHERE c.type = 'job'
            """
            if not include_deleted:
                query += "\nAND (NOT IS_DEFINED(c.deleted) OR c.deleted = false)"
            
            if filter_user_id:
                query += "\nAND c.user_id = @filter_user_id"
            if search and search.strip():
                query += "\nAND (CONTAINS(c.id, @search, true) OR CONTAINS(c.displayname, @search, true) OR CONTAINS(c.display_name, @search, true) OR CONTAINS(c.file_name, @search, true) OR CONTAINS(c.filename, @search, true))"

            query += "\nORDER BY c.created_at DESC"
            query += "\nOFFSET @offset LIMIT @limit"

            async def fetch_count():
                items = await self.repository.query(count_query, count_params)
                return items[0] if items else 0

            async def fetch_items():
                return await self.repository.query(
                    query,
                    count_params + [{"name": "@offset", "value": offset}, {"name": "@limit", "value": limit}],
                )

            total, items = await asyncio.gather(fetch_count(), fetch_items())
            
            # Enrich jobs with display names and file URLs
            enriched_jobs = await self.job_service.enrich_jobs_file_urls(items)

            return {"jobs": list(enriched_jobs), "total_count": total}

        except DatabaseError as e:
            logger.error(
                "all_jobs_database_error",
                include_deleted=include_deleted,
                filter_user_id=filter_user_id,
                error=str(e),
            )
            return {"jobs": [], "total_count": 0, "error": "Database service unavailable"}
        except JOB_MANAGEMENT_ERRORS as e:
            logger.error(
                "all_jobs_fetch_failed",
                include_deleted=include_deleted,
                filter_user_id=filter_user_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return {"jobs": [], "total_count": 0, "error": str(e)}

    def close(self):
        """Close any resources - placeholder for consistency"""
        logger.info("job_management_service_closed")


async def invalidate_job_cache(job_id: str):
    """Helper exported for tests and consumers to invalidate job cache via job_service.

    Tests patch this module-level helper; forward to job_service.invalidate_job_cache
    when available.
    """
    try:
        from .job_service import invalidate_job_cache as _inv
        if callable(_inv):
            await _inv(job_id)
            return
    except JOB_MANAGEMENT_ERRORS:
        # Best-effort - do not raise from this helper
        return
