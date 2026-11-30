"""Deep Cosmos DB persistence module for jobs, source leases, and reanalysis operations.

Consolidates all job-state reads, optimistic-concurrency ETag retries, per-source
claim leases, upload run admission, and reanalysis operation state behind one
shared client and one concurrency engine.
"""

from __future__ import annotations

import copy
import json
import logging
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from math import ceil
from pathlib import PurePosixPath
from threading import Event, Thread
from typing import Any, Callable, Dict, Iterator, Optional, Tuple
from urllib.parse import unquote, urlsplit

from azure.core import MatchConditions
from azure.cosmos import CosmosClient
from azure.cosmos.exceptions import (
    CosmosHttpResponseError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

from config import AppConfig
from core.contracts import JobPipelineInput, PipelineMode
from core.errors import (
    COSMOS_SERVICE_ERRORS,
    CheckpointContentionError,
    ClaimLostError,
    CosmosServiceError,
    SUBMISSION_UNCONFIRMED,
    explain_failure,
)
from core.job_status import DocumentStatus, JobStatus
from core.logging import get_logger
from core.retry import DEFAULT_ETAG_RETRY_ATTEMPTS, run_with_etag_retry
from transcripts.file_types import get_file_type
from usage import emit_processing_outcome

logger = get_logger(__name__)

MAX_JOB_WRITE_RETRIES = 4
FILE_CLAIM_DURATION = timedelta(minutes=15)
REANALYSIS_ACTIVE_STATUSES = frozenset({"pending_enqueue", "queued", "running", "retrying"})
REANALYSIS_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "enqueue_failed"})
REANALYSIS_LOCK_PREFIX = "reprocess-lock:"


def decode_upload_command(body: bytes | str) -> Dict[str, Any]:
    """Validate an initial upload queue command."""
    command = json.loads(body)
    if not isinstance(command, dict) or command.get("schema_version") != 1:
        raise ValueError("Invalid initial processing command")
    if not isinstance(command.get("job_id"), str) or not command["job_id"].strip():
        raise ValueError("Initial processing command requires a job ID")
    return command


def build_single_source(job: Dict[str, Any], *, now: Optional[Callable[[], datetime]] = None) -> Dict[str, Any]:
    """Represent a legacy single-file job using the canonical documents[] manifest."""
    clock = now or (lambda: datetime.now(UTC))
    path = job.get("file_path") or ""
    name = job.get("file_name") or unquote(PurePosixPath(urlsplit(path).path).name)
    source: Dict[str, Any] = {
        "id": job["id"],
        "source_id": "D1",
        "file_name": name,
        "file_path": path,
        "file_size_bytes": job.get("file_size_bytes"),
        "audio_duration_minutes": job.get("audio_duration_minutes"),
        "status": DocumentStatus.UPLOADED,
        "upload_retry_count": 0,
        "processing_retry_count": job.get("manual_retry_count", 0),
    }
    if job.get("transcription_file_path"):
        source.update(
            status=DocumentStatus.PROCESSED,
            text_path=job["transcription_file_path"],
        )
    elif job.get("transcription_id") and not job["transcription_id"].startswith("fast_"):
        source.update(
            speech_job_id=job["transcription_id"],
            speech_started_at=job.get("updated_at") or clock().isoformat(),
        )
    elif job.get("transcription_id") or (
        job.get("status") == JobStatus.TRANSCRIBING
        and get_file_type(PurePosixPath(name).suffix) == "audio"
    ):
        # An interrupted submission may already have incurred a Speech charge.
        source.update(
            status=DocumentStatus.PROCESSING_FAILED,
            failure=SUBMISSION_UNCONFIRMED.copy(),
        )
    return source


def interruption_reason(source: Dict[str, Any], exc: BaseException) -> Dict[str, Any]:
    """Choose the safe failure explanation when a source step is interrupted."""
    if source.get("speech_submission_started") and not (
        source.get("speech_job_id") or source.get("fast_result_path")
    ):
        return SUBMISSION_UNCONFIRMED.copy()
    return explain_failure(exc)


class JobStore:
    """Single deep module owning Cosmos DB job records, source claims, and reanalysis ops."""

    RETENTION_DAYS = 30

    def __init__(
        self,
        config: AppConfig,
        credential: Any = None,
        cosmos_client: Optional[CosmosClient] = None,
        *,
        now: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.config = config
        self.now = now or (lambda: datetime.now(UTC))

        cosmos_key = getattr(config, "cosmos_key", None)
        if cosmos_key:
            self.credential = cosmos_key
        elif credential is not None:
            self.credential = credential
        else:
            try:
                from azure.identity import DefaultAzureCredential

                self.credential = DefaultAzureCredential(logging_enable=True)
            except (ImportError, ModuleNotFoundError):
                self.credential = None

        self.client = (
            cosmos_client
            if cosmos_client is not None
            else CosmosClient(url=config.cosmos_endpoint, credential=self.credential)
        )
        self.database = self.client.get_database_client(config.cosmos_database)
        self.jobs_container = self.database.get_container_client(
            config.cosmos_jobs_container
        )
        self.prompts_container = self.database.get_container_client(
            config.cosmos_prompts_container
        )

    # ------------------------------------------------------------------
    # Template catalog access
    # ------------------------------------------------------------------

    @property
    def templates(self):
        from analysis.templates import TemplateCatalog

        return TemplateCatalog(self.prompts_container)

    def get_inference_catalog(self):
        return self.templates.get_inference_catalog()

    def get_prompts(self, subcategory_id: str):
        return self.templates.get_prompts(subcategory_id)

    def get_prompt_metadata(self, subcategory_id: str):
        return self.templates.get_prompt_metadata(subcategory_id)

    # ------------------------------------------------------------------
    # Low-level Cosmos reads, retention TTL, and conditional writes
    # ------------------------------------------------------------------

    def get_job_by_id(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a job record by ID, returning None if not found."""
        try:
            job = self.jobs_container.read_item(item=job_id, partition_key=job_id)
            return job if job else None
        except COSMOS_SERVICE_ERRORS as exc:
            if isinstance(exc, CosmosHttpResponseError) and exc.status_code == 404:
                return None
            logger.error(
                "cosmos_job_lookup_failed",
                job_id=job_id,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            raise CosmosServiceError(f"Error retrieving job by id: {exc}") from exc

    def replace_if_current(self, job: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Replace a job only if its ETag still matches, preserving its retention TTL."""
        self.preserve_expiry_deadline(job)
        try:
            return self.jobs_container.replace_item(
                item=job["id"],
                body=job,
                etag=job["_etag"],
                match_condition=MatchConditions.IfNotModified,
            )
        except CosmosHttpResponseError as exc:
            if exc.status_code == 412:
                return None
            raise

    def upsert_job(self, job: Dict[str, Any]) -> Dict[str, Any]:
        """Insert or update a job document in Cosmos DB."""
        try:
            self.preserve_expiry_deadline(job)
            return self.jobs_container.upsert_item(body=job)
        except COSMOS_SERVICE_ERRORS as exc:
            logger.error(
                "cosmos_job_upsert_failed",
                job_id=job.get("id"),
                error=str(exc),
                error_type=type(exc).__name__,
            )
            raise CosmosServiceError(f"Error upserting job: {exc}") from exc

    def create_job_if_missing(self, job: Dict[str, Any]) -> Dict[str, Any]:
        """Create a deterministic reanalysis output job without overwriting a retry."""
        try:
            self.preserve_expiry_deadline(job)
            return self.jobs_container.create_item(body=job)
        except CosmosResourceExistsError:
            existing_job = self.get_job_by_id(str(job["id"]))
            if existing_job is None:
                raise CosmosServiceError(
                    f"Job {job['id']} exists but could not be read"
                )
            return existing_job
        except COSMOS_SERVICE_ERRORS as exc:
            raise CosmosServiceError(
                f"Error creating reprocess output job: {exc}"
            ) from exc

    def preserve_expiry_deadline(self, job: Dict[str, Any]) -> None:
        """Keep Function writes from extending a recording's Cosmos TTL."""
        now = self.now()
        expires_at = self.parse_expiry(job.get("expires_at"))
        if expires_at is None:
            created_at = self.parse_expiry(job.get("created_at"))
            expires_at = (created_at or now) + timedelta(days=self.RETENTION_DAYS)
            job["expires_at"] = expires_at.isoformat()
        job["ttl"] = max(1, ceil((expires_at - now).total_seconds()))

    @staticmethod
    def parse_expiry(value: Any) -> Optional[datetime]:
        if isinstance(value, datetime):
            return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)

    # ------------------------------------------------------------------
    # Upload admission (queue -> unified JobPipelineInput)
    # ------------------------------------------------------------------

    def prepare_upload_run(
        self,
        command: Dict[str, Any],
        *,
        max_active_sources: Optional[int] = None,
        max_active_summaries: Optional[int] = None,
    ) -> Optional[JobPipelineInput]:
        """Validate an upload command, normalize single-file jobs, and return pipeline input."""
        job_id = command["job_id"]
        generation = command.get("generation") or job_id
        active_sources = max_active_sources or getattr(
            self.config, "pipeline_max_active_sources", 2
        )
        active_summaries = max_active_summaries or getattr(
            self.config, "pipeline_max_active_summaries", 2
        )

        def attempt() -> Tuple[bool, Optional[JobPipelineInput]]:
            job = self.get_job_by_id(job_id)
            if (
                not job
                or job.get("type") != "job"
                or job.get("deleted")
                or job.get("document_draft")
                or job.get("status") not in JobStatus.eligible_for_processing()
            ):
                return True, None
            if (job.get("processing_generation") or job_id) != generation:
                return True, None
            if job.get("processing_finished_generation") == generation:
                return True, None
            if (
                not job.get("processing_workflow")
                and job.get("status") == JobStatus.ANALYSING
                and job.get("analysis_file_path")
            ):
                return True, None
            expiry = self.parse_expiry(job.get("expires_at"))
            if expiry and expiry <= self.now():
                return True, None
            if job.get("processing_workflow") not in (None, "mixed_files_v1"):
                raise ValueError("Unsupported upload workflow version")

            if (
                job.get("processing_workflow")
                and job.get("documents")
                and job.get("processing_generation")
            ):
                return True, self._pipeline_input_for(
                    job,
                    generation=generation,
                    max_active_sources=active_sources,
                    max_active_summaries=active_summaries,
                )

            claim = job.get("processing_claim") or {}
            claim_expiry = self.parse_expiry(claim.get("expires_at"))
            if claim_expiry and claim_expiry > self.now():
                return True, None

            updated = dict(
                job,
                documents=job.get("documents") or [build_single_source(job, now=self.now)],
                processing_workflow="mixed_files_v1",
                processing_generation=generation,
            )
            updated.pop("processing_claim", None)
            saved = self.replace_if_current(updated)
            if saved is None:
                return False, None
            return True, self._pipeline_input_for(
                saved,
                generation=generation,
                max_active_sources=active_sources,
                max_active_summaries=active_summaries,
            )

        return run_with_etag_retry(
            attempt,
            max_attempts=DEFAULT_ETAG_RETRY_ATTEMPTS,
            exhausted_message="The accepted job changed while preparing its files",
        )

    @staticmethod
    def _pipeline_input_for(
        job: Dict[str, Any],
        *,
        generation: str,
        max_active_sources: int,
        max_active_summaries: int,
    ) -> JobPipelineInput:
        pending_ids = tuple(
            doc["id"]
            for doc in job.get("documents") or ()
            if doc.get("status") in DocumentStatus.pending_extraction_states()
        )
        return JobPipelineInput(
            mode=PipelineMode.INITIAL,
            job_id=str(job["id"]),
            generation=generation,
            pending_source_ids=pending_ids,
            max_active_sources=max_active_sources,
            max_active_summaries=max_active_summaries,
        )

    # ------------------------------------------------------------------
    # Active run guards & per-source claims / leases
    # ------------------------------------------------------------------

    def read_active_job(self, job_id: str, generation: str) -> Dict[str, Any]:
        """Read a job and assert that the given processing generation is still live."""
        job = self.get_job_by_id(job_id)
        expiry = self.parse_expiry(job.get("expires_at")) if job else None
        if (
            not job
            or job.get("deleted")
            or job.get("type") != "job"
            or JobStatus.is_terminal(str(job.get("status", "")))
            or not generation
            or job.get("document_draft")
            or job.get("processing_generation") != generation
            or job.get("processing_finished_generation") == generation
            or (expiry and expiry <= self.now())
        ):
            raise ClaimLostError("This batch is no longer current")
        return job

    def update_active_run(
        self,
        job_id: str,
        generation: str,
        mutate: Callable[[Dict[str, Any]], Any],
        *,
        max_attempts: int = DEFAULT_ETAG_RETRY_ATTEMPTS,
    ) -> Any:
        """Atomically mutate an active processing run with ETag optimistic concurrency."""

        def attempt() -> Tuple[bool, Any]:
            previous = self.read_active_job(job_id, generation)
            job = copy.deepcopy(previous)
            result = mutate(job)
            if job == previous:
                return True, result
            job["updated_at"] = self.now().isoformat()
            if self.replace_if_current(job) is not None:
                return True, result
            return False, None

        return run_with_etag_retry(
            attempt,
            max_attempts=max_attempts,
            exhausted_message="File progress changed too frequently",
        )

    @staticmethod
    def get_source(job: Dict[str, Any], source_id: str) -> Dict[str, Any]:
        return next(doc for doc in job["documents"] if doc["id"] == source_id)

    def _require_source_claim(
        self,
        job: Dict[str, Any],
        source_id: str,
        token: str,
        *,
        error_message: str = "Another activity owns this source",
    ) -> Dict[str, Any]:
        source = self.get_source(job, source_id)
        claim = source.get("activity_claim") or {}
        expiry = self.parse_expiry(claim.get("expires_at"))
        if claim.get("token") != token or not expiry or expiry <= self.now():
            raise ClaimLostError(error_message)
        return source

    def claim_source(
        self, job_id: str, generation: str, source_id: str
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
        """Acquire an exclusive timed lease on one source document."""
        token = str(uuid.uuid4())

        def reserve(job: Dict[str, Any]):
            source = self.get_source(job, source_id)
            if source["status"] not in DocumentStatus.pending_extraction_states():
                return None, None, source["status"]
            claim = source.get("activity_claim") or {}
            expiry = self.parse_expiry(claim.get("expires_at"))
            if expiry and expiry > self.now():
                return None, None, "waiting"
            source["activity_claim"] = {
                "token": token,
                "expires_at": (self.now() + FILE_CLAIM_DURATION).isoformat(),
            }
            source["status"] = DocumentStatus.PROCESSING
            job["status"] = JobStatus.TRANSCRIBING
            return token, copy.deepcopy(source), None

        return self.update_active_run(job_id, generation, reserve)

    @contextmanager
    def lease_source(
        self, job_id: str, generation: str, source_id: str, token: str
    ) -> Iterator[None]:
        """Keep a source claim alive on a background heartbeat thread during long work."""
        stop = Event()

        def extend(job: Dict[str, Any]) -> None:
            source = self._require_source_claim(job, source_id, token)
            source["activity_claim"]["expires_at"] = (
                self.now() + FILE_CLAIM_DURATION
            ).isoformat()

        def renew() -> None:
            while not stop.wait(FILE_CLAIM_DURATION.total_seconds() / 3):
                try:
                    self.update_active_run(job_id, generation, extend)
                except ClaimLostError:
                    return
                except Exception:
                    logging.getLogger(__name__).exception("Source claim renewal failed")

        thread = Thread(target=renew, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def ensure_source_claim(
        self, job_id: str, generation: str, source_id: str, token: str
    ) -> None:
        self._require_source_claim(
            self.read_active_job(job_id, generation), source_id, token
        )

    def save_source_checkpoint(
        self, job_id: str, generation: str, source_id: str, token: str, **updates: Any
    ) -> None:
        """Persist intermediate source progress while retaining the active claim."""

        def checkpoint(job: Dict[str, Any]) -> None:
            source = self._require_source_claim(job, source_id, token)
            source.update(updates)

        self.update_active_run(job_id, generation, checkpoint)

    def release_source_claim(
        self, job_id: str, generation: str, source_id: str, token: str, **updates: Any
    ) -> None:
        """Persist final or waiting source progress and release the active claim."""

        def release(job: Dict[str, Any]) -> None:
            source = self._require_source_claim(job, source_id, token)
            source.update(updates)
            source.pop("activity_claim", None)

        self.update_active_run(job_id, generation, release)

    def register_source_artifact(
        self,
        job_id: str,
        generation: str,
        source_id: str,
        token: str,
        artifact_url: str,
    ) -> None:
        """Register a source artifact URL before upload so deletion can clean orphans."""

        def register(job: Dict[str, Any]) -> None:
            self._require_source_claim(
                job, source_id, token, error_message="Source ownership changed"
            )
            paths = job.setdefault("processing_artifact_paths", [])
            if artifact_url not in paths:
                paths.append(artifact_url)

        self.update_active_run(job_id, generation, register)

    def record_source_interruption(
        self,
        job_id: str,
        generation: str,
        source_id: str,
        *,
        failure: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Mark an interrupted source as failed unless another active claim owns it."""

        def settle(job: Dict[str, Any]) -> str:
            source = self.get_source(job, source_id)
            if source["status"] not in DocumentStatus.pending_extraction_states():
                return source["status"]
            expiry = self.parse_expiry(
                (source.get("activity_claim") or {}).get("expires_at")
            )
            if expiry and expiry > self.now():
                return "waiting"
            resolved_failure = failure or interruption_reason(source, TimeoutError())
            source.update(
                status=DocumentStatus.PROCESSING_FAILED,
                failure=resolved_failure,
            )
            source.pop("activity_claim", None)
            return DocumentStatus.PROCESSING_FAILED

        return self.update_active_run(job_id, generation, settle)

    # ------------------------------------------------------------------
    # Run-level artifacts, publication, and failure recording
    # ------------------------------------------------------------------

    def register_job_artifact(
        self, job_id: str, generation: str, artifact_url: str
    ) -> None:
        def register(job: Dict[str, Any]) -> None:
            paths = job.setdefault("processing_artifact_paths", [])
            if artifact_url not in paths:
                paths.append(artifact_url)

        self.update_active_run(job_id, generation, register)

    def update_run_fields(
        self, job_id: str, generation: str, **changes: Any
    ) -> None:
        self.update_active_run(job_id, generation, lambda job: job.update(changes))

    def publish_initial_brief(
        self, job_id: str, generation: str, **changes: Any
    ) -> None:
        """Publish a completed initial brief while retaining old paths for cleanup."""

        def publish(job: Dict[str, Any]) -> None:
            artifacts = job.setdefault("processing_artifact_paths", [])
            for old in [job, *(job.get("analysis_attempts") or [])]:
                path = old.get("analysis_file_path")
                if path and path not in artifacts:
                    artifacts.append(path)
            job.update(changes, processing_finished_generation=generation)

        self.update_active_run(job_id, generation, publish)

    def fail_initial_run(
        self, job_id: str, generation: str, failure: Dict[str, Any]
    ) -> None:
        """Mark an active initial processing run as failed and emit usage telemetry."""
        job = self.read_active_job(job_id, generation)
        self.update_run_fields(
            job_id,
            generation,
            status=JobStatus.FAILED,
            processing_finished_generation=generation,
            analysis_in_progress=False,
            failure=failure,
            error_message=failure["reason"],
        )
        emit_processing_outcome(job, job["id"], "failed")

    # ------------------------------------------------------------------
    # Job status updates & reanalysis result commits (shared ETag loop)
    # ------------------------------------------------------------------

    def update_job_status(
        self,
        job_id: str,
        status: str,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Update job status and additional fields without overwriting concurrent changes."""
        try:

            def attempt() -> Tuple[bool, Optional[Dict[str, Any]]]:
                job = self.get_job_by_id(job_id)
                if not job:
                    raise ValueError(f"Job not found: {job_id}")
                etag = job.get("_etag")
                if not etag:
                    raise ValueError(f"Job {job_id} has no ETag")

                updates = kwargs.copy()
                new_analysis_path = updates.get("analysis_file_path")
                if new_analysis_path:
                    attempts = self._analysis_attempts_with_previous_result(job)
                    if not any(
                        a.get("analysis_file_path") == new_analysis_path
                        for a in attempts
                    ):
                        new_attempt: Dict[str, Any] = {
                            "attempt": len(attempts) + 1,
                            "analysis_file_path": new_analysis_path,
                            "created_at": self.now().isoformat(),
                        }
                        if "analysis_provider" in updates:
                            new_attempt["analysis_provider"] = updates["analysis_provider"]
                        attempts.append(new_attempt)
                    updates["analysis_attempts"] = attempts
                    updates["analysis_latest_attempt"] = (
                        attempts[-1].get("attempt") if attempts else None
                    )

                job.update(
                    {
                        "status": status,
                        "updated_at": self.now().isoformat(),
                        **updates,
                    }
                )
                saved = self.replace_if_current(job)
                return (saved is not None), saved

            return run_with_etag_retry(
                attempt,
                max_attempts=MAX_JOB_WRITE_RETRIES,
                exhausted_message=f"Job {job_id} changed too frequently to update status",
                error_factory=CosmosServiceError,
            )
        except COSMOS_SERVICE_ERRORS as exc:
            logger.error(
                "cosmos_job_status_update_failed",
                job_id=job_id,
                status=status,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            raise CosmosServiceError(f"Error updating job status: {exc}") from exc

    def commit_reanalysis_result(
        self,
        job_id: str,
        *,
        job_updates: Dict[str, Any],
        analysis_attempt: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], int]:
        """Merge one idempotent reanalysis attempt into the latest job document."""

        def attempt() -> Tuple[bool, Optional[Tuple[Dict[str, Any], int]]]:
            job = self.get_job_by_id(job_id)
            if job is None:
                raise CosmosServiceError(f"Job not found: {job_id}")
            if not job.get("_etag"):
                raise CosmosServiceError(f"Job {job_id} has no ETag")

            attempts = self._analysis_attempts_with_previous_result(job)
            operation_id = analysis_attempt.get("reprocess_operation_id")
            matching = next(
                (
                    item
                    for item in attempts
                    if operation_id and item.get("reprocess_operation_id") == operation_id
                ),
                None,
            )
            if matching is None:
                saved_attempt = {**analysis_attempt, "attempt": len(attempts) + 1}
                attempts.append(saved_attempt)
                attempt_number = int(saved_attempt["attempt"])
            else:
                attempt_number = int(matching["attempt"])

            job.update(job_updates)
            job["analysis_attempts"] = attempts
            job["analysis_latest_attempt"] = attempt_number
            try:
                saved = self.replace_if_current(job)
            except CosmosHttpResponseError as exc:
                raise CosmosServiceError(
                    f"Error committing reprocess result: {exc}"
                ) from exc
            if saved is None:
                return False, None
            return True, (saved, attempt_number)

        return run_with_etag_retry(
            attempt,
            max_attempts=MAX_JOB_WRITE_RETRIES,
            exhausted_message=f"Job {job_id} changed too frequently to commit reprocess result",
            error_factory=CosmosServiceError,
        )

    @staticmethod
    def _analysis_attempts_with_previous_result(
        job: Dict[str, Any],
    ) -> list[Dict[str, Any]]:
        existing = job.get("analysis_attempts")
        attempts = (
            [dict(item) for item in existing if isinstance(item, dict)]
            if isinstance(existing, list)
            else []
        )
        previous_path = job.get("analysis_file_path")
        if previous_path and not any(
            item.get("analysis_file_path") == previous_path for item in attempts
        ):
            attempts.append(
                {
                    "attempt": len(attempts) + 1,
                    "analysis_file_path": previous_path,
                    "created_at": (
                        job.get("analysis_completed_at")
                        or job.get("updated_at")
                        or job.get("created_at")
                    ),
                }
            )
        return attempts

    # ------------------------------------------------------------------
    # Reanalysis operation state & job lock (replaces AnalysisRequests)
    # ------------------------------------------------------------------

    def claim_reanalysis_operation(
        self, operation_id: str, dequeue_count: int
    ) -> Optional[Dict[str, Any]]:
        """Claim a queued reanalysis operation once for this queue delivery."""

        def attempt() -> Tuple[bool, Optional[Dict[str, Any]]]:
            operation = self._get_reanalysis_operation(operation_id)
            status = str(operation.get("status"))
            if status in REANALYSIS_TERMINAL_STATUSES:
                return True, None
            if status not in REANALYSIS_ACTIVE_STATUSES:
                raise RuntimeError(
                    f"Reprocess operation {operation_id} has invalid status {status!r}"
                )
            previous_dequeue = int(operation.get("dequeue_count") or 0)
            if status in {"running", "retrying"} and dequeue_count <= previous_dequeue:
                return True, None

            timestamp = self.now().isoformat()
            operation.update(
                {
                    "status": "running",
                    "dequeue_count": dequeue_count,
                    "attempt_count": int(operation.get("attempt_count") or 0) + 1,
                    "started_at": timestamp,
                    "updated_at": timestamp,
                    "error": None,
                }
            )
            saved = self._replace_operation_if_unchanged(operation)
            return (saved is not None), saved

        return run_with_etag_retry(
            attempt,
            max_attempts=MAX_JOB_WRITE_RETRIES,
            exhausted_message=f"Could not claim reprocess operation {operation_id}",
            error_factory=RuntimeError,
        )

    def get_reanalysis_operation(self, operation_id: str) -> Optional[Dict[str, Any]]:
        """Read a reanalysis operation record, returning None if not found."""
        try:
            operation = self.jobs_container.read_item(
                item=operation_id,
                partition_key=operation_id,
            )
        except CosmosResourceNotFoundError:
            return None
        if not isinstance(operation, dict) or operation.get("type") != "reprocess_operation":
            return None
        return operation

    def mark_reanalysis_retrying(self, operation_id: str, error: str) -> Dict[str, Any]:
        return self._update_reanalysis_operation(
            operation_id,
            {
                "status": "retrying",
                "error": error,
                "last_failed_at": self.now().isoformat(),
            },
            skip_if_statuses=REANALYSIS_TERMINAL_STATUSES,
        )

    def mark_reanalysis_succeeded(
        self,
        operation_id: str,
        *,
        output_job_id: str,
        analysis_attempt_number: Optional[int],
    ) -> Dict[str, Any]:
        return self._update_reanalysis_operation(
            operation_id,
            {
                "status": "succeeded",
                "output_job_id": output_job_id,
                "analysis_attempt_number": analysis_attempt_number,
                "completed_at": self.now().isoformat(),
                "error": None,
            },
        )

    def mark_reanalysis_failed(self, operation_id: str, error: str) -> Dict[str, Any]:
        """Mark an operation failed unless it has already succeeded."""
        return self._update_reanalysis_operation(
            operation_id,
            {
                "status": "failed",
                "error": error,
                "failed_at": self.now().isoformat(),
            },
            skip_if_statuses=frozenset({"succeeded"}),
        )

    def release_reanalysis_lock(self, job_id: str, operation_id: str) -> None:
        lock_id = f"{REANALYSIS_LOCK_PREFIX}{job_id}"
        try:
            lock = self.jobs_container.read_item(item=lock_id, partition_key=lock_id)
        except CosmosResourceNotFoundError:
            return
        if lock.get("operation_id") != operation_id:
            return
        try:
            self.jobs_container.delete_item(
                item=lock_id,
                partition_key=lock_id,
                etag=lock.get("_etag"),
                match_condition=MatchConditions.IfNotModified,
            )
        except CosmosResourceNotFoundError:
            return
        except CosmosHttpResponseError as exc:
            if exc.status_code != 412:
                raise

    def _update_reanalysis_operation(
        self,
        operation_id: str,
        updates: Dict[str, Any],
        *,
        skip_if_statuses: frozenset[str] = frozenset(),
    ) -> Dict[str, Any]:
        def attempt() -> Tuple[bool, Optional[Dict[str, Any]]]:
            operation = self._get_reanalysis_operation(operation_id)
            if skip_if_statuses and str(operation.get("status")) in skip_if_statuses:
                return True, operation
            operation.update(updates)
            operation["updated_at"] = self.now().isoformat()
            saved = self._replace_operation_if_unchanged(operation)
            return (saved is not None), saved

        return run_with_etag_retry(
            attempt,
            max_attempts=MAX_JOB_WRITE_RETRIES,
            exhausted_message=f"Could not update reprocess operation {operation_id}",
            error_factory=RuntimeError,
        )

    def _get_reanalysis_operation(self, operation_id: str) -> Dict[str, Any]:
        try:
            operation = self.jobs_container.read_item(
                item=operation_id,
                partition_key=operation_id,
            )
        except CosmosResourceNotFoundError as exc:
            raise RuntimeError(f"Reprocess operation not found: {operation_id}") from exc
        if operation.get("type") != "reprocess_operation":
            raise RuntimeError(f"Item {operation_id} is not a reprocess operation")
        return operation

    def _replace_operation_if_unchanged(
        self, operation: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        etag = operation.get("_etag")
        if not etag:
            raise RuntimeError(f"Reprocess operation {operation['id']} has no ETag")
        try:
            return self.jobs_container.replace_item(
                item=operation["id"],
                body=operation,
                etag=etag,
                match_condition=MatchConditions.IfNotModified,
            )
        except CosmosHttpResponseError as exc:
            if exc.status_code == 412:
                return None
            raise
