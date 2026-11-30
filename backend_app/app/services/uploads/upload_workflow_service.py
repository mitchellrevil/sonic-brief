from __future__ import annotations

import asyncio
import json
import os
import tempfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from urllib.parse import urlparse, unquote
from typing import Any, Dict, Optional

from fastapi import UploadFile
from azure.core.exceptions import ResourceModifiedError

from ...core.errors.domain import (
    ApplicationError,
    ErrorCode,
    ResourceNotFoundError,
    ValidationError,
)
from ...models.job_source import teams_source_metadata
from ...core.logging import get_logger
from ...schemas.uploads import UploadAttachmentTarget
from ...services.interfaces import AnalyticsServiceInterface
from ...services.jobs.document_job_service import DocumentJobService, upload_limit_mb
from ...services.jobs.job_service import JobService
from ...services.prompts.prompt_catalog import PromptCatalog
from ...services.storage.blob_service import StorageService
from ...utils.file_utils import FileUtils
from ...utils.transcription_hints import session_transcription_phrases
from .upload_grant import UploadGrant
from .recording_consent import build_recording_consent_metadata

logger = get_logger(__name__)

UPLOAD_CONCURRENCY_LIMIT = 5
MAX_FILE_SIZE_BYTES = FileUtils.MAX_UPLOAD_BYTES
UPLOAD_BEST_EFFORT_ERRORS = (RuntimeError, OSError, ValueError, TypeError)

_upload_semaphore = asyncio.Semaphore(UPLOAD_CONCURRENCY_LIMIT)


async def validate_prompt_template_usage(
    *,
    prompt_catalog: PromptCatalog,
    current_user: Dict[str, Any],
    prompt_subcategory_id: Optional[str],
    prompt_category_id: Optional[str] = None,
    pre_session_form_data: Any = None,
) -> None:
    if not prompt_subcategory_id:
        return

    template = await prompt_catalog.require_runtime_template(
        prompt_subcategory_id,
        current_user=current_user,
    )

    if (
        prompt_category_id
        and template.get("folder_id")
        and template.get("folder_id") != prompt_category_id
    ):
        raise ValidationError(
            "Prompt category does not match the selected prompt type.",
            field="prompt_category_id",
        )

    if isinstance(pre_session_form_data, str):
        try:
            pre_session_form_data = json.loads(pre_session_form_data)
        except json.JSONDecodeError:
            pre_session_form_data = None
    try:
        session_transcription_phrases(template, pre_session_form_data)
    except ValueError as exc:
        raise ValidationError(str(exc), field="pre_session_form_data") from exc


class UploadWorkflowService:
    """Own upload admission, metadata construction, job creation, and analytics."""

    def __init__(
        self,
        *,
        storage_service: StorageService,
        job_service: JobService,
        analytics_service: AnalyticsServiceInterface,
        prompt_catalog: PromptCatalog,
        upload_semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self.storage_service = storage_service
        self.job_service = job_service
        self.analytics_service = analytics_service
        self.prompt_catalog = prompt_catalog
        self.upload_semaphore = upload_semaphore or _upload_semaphore

    async def request_upload_token(
        self,
        *,
        filename: str,
        file_size: Optional[int],
        current_user: Dict[str, Any],
        action_id: str | None = None,
    ) -> Dict[str, Any]:
        user_id = current_user.get("id")

        safe_filename = self._safe_filename(filename, user_id)
        if file_size is not None and file_size > MAX_FILE_SIZE_BYTES:
            raise ApplicationError(
                f"File too large. Maximum allowed size is {MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB.",
                ErrorCode.INVALID_INPUT,
                status_code=413,
            )

        sas_info = await self.storage_service.generate_upload_sas(safe_filename, user_id)
        return {
            "sas_url": sas_info["sas_url"],
            "blob_url": sas_info["blob_url"],
            "blob_name": sas_info["blob_name"],
            "container": sas_info["container"],
            "expiry": sas_info["expiry"],
            "filename": safe_filename,
            "upload_grant": UploadGrant(self.storage_service.config.jwt_secret_key).issue(
                owner=user_id, blob_url=sas_info["blob_url"], filename=safe_filename, action_id=action_id,
            ) if action_id else None,
        }

    async def renew_upload_token(self, *, upload_grant: str, action_id: str, current_user: Dict[str, Any]) -> Dict[str, Any]:
        owner = current_user.get("id")
        grant = UploadGrant(self.storage_service.config.jwt_secret_key).verify(
            upload_grant, owner=owner, action_id=action_id,
        )
        blob_url = grant["blob_url"]
        filename = grant["filename"]
        if not self.storage_service.is_expected_direct_upload_blob(
            blob_url=blob_url, original_filename=filename, owner_user_id=owner,
        ):
            raise ValidationError("Invalid upload reference.", field="upload_grant")
        if await self.job_service.has_direct_submission(blob_url, owner):
            raise ApplicationError("This upload has already been submitted.", ErrorCode.RESOURCE_CONFLICT, status_code=409)
        # Only the signed server-issued location can reach this internal minting API.
        blob_name = unquote(urlparse(blob_url).path.strip("/").split("/", 1)[1])
        sas_info = await self.storage_service.generate_upload_sas(
            filename, owner, blob_name=blob_name,
            session_expiry=datetime.fromtimestamp(grant["expires"], UTC),
        )
        return {**sas_info, "filename": filename, "upload_grant": upload_grant}

    async def complete_direct_upload(
        self,
        *,
        blob_url: str,
        filename: str,
        current_user: Dict[str, Any],
        prompt_category_id: Optional[str] = None,
        prompt_subcategory_id: Optional[str] = None,
        pre_session_form_data: Optional[Dict[str, Any]] = None,
        audio_duration_seconds: Optional[float] = None,
        audio_duration_minutes: Optional[float] = None,
        recording_settings: Optional[Dict[str, Any]] = None,
        recording_consent: Optional[Dict[str, Any]] = None,
        teams_event_id: Optional[str] = None,
        attachment: UploadAttachmentTarget | None = None,
    ) -> Dict[str, Any]:
        user_id = current_user.get("id")
        safe_filename = self._safe_filename(filename, user_id)

        # A completed submission is keyed by its owner and blob reference, so
        # recover it before applying filename checks to a retry payload.
        if attachment is None:
            existing_job = await self.job_service.get_direct_submission(blob_url, current_user)
            if existing_job:
                return existing_job

        if not self.storage_service.is_expected_direct_upload_blob(
            blob_url=blob_url,
            original_filename=safe_filename,
            owner_user_id=user_id,
        ):
            raise ValidationError("Invalid upload reference.", field="blob_url")

        if attachment is not None:
            return await DocumentJobService(self.job_service).complete_upload(
                attachment.job_id,
                attachment.document_id,
                current_user,
                safe_filename,
                blob_url,
                self._validated_direct_file(
                    blob_url, safe_filename, user_id, upload_limit_mb(safe_filename) * 1024 * 1024,
                    duration_hint=attachment.audio_duration_seconds,
                ),
                retry=attachment.retry,
            )

        await validate_prompt_template_usage(
            prompt_catalog=self.prompt_catalog,
            current_user=current_user,
            prompt_subcategory_id=prompt_subcategory_id,
            prompt_category_id=prompt_category_id,
            pre_session_form_data=pre_session_form_data,
        )

        metadata = self._build_direct_metadata(
            prompt_category_id=prompt_category_id,
            prompt_subcategory_id=prompt_subcategory_id,
            pre_session_form_data=pre_session_form_data,
            audio_duration_seconds=audio_duration_seconds,
            audio_duration_minutes=audio_duration_minutes,
            recording_settings=recording_settings,
            recording_consent=recording_consent,
            current_user=current_user,
        )
        metadata.update(teams_source_metadata(teams_event_id))
        from ...core.telemetry import trace_metadata
        metadata["telemetry_context"] = trace_metadata()

        async with self._validated_direct_file(
            blob_url, safe_filename, user_id, MAX_FILE_SIZE_BYTES,
        ) as (tmp_path, total_bytes, duration_metadata):
            metadata.update(duration_metadata)
            metadata["upload_method"] = "direct"
            metadata["file_size_bytes"] = total_bytes
            created_job = await self.job_service.upload_and_create_direct_submission(
                file_path=tmp_path,
                original_filename=safe_filename,
                owner_user=current_user,
                source_blob_url=blob_url,
                metadata=metadata,
            )
        self._schedule_job_created_tracking(
            created_job=created_job,
            user_id=user_id,
            filename=safe_filename,
            metadata=metadata,
            upload_method="direct",
            file_size_bytes=created_job.get("file_size_bytes", 0) or 0,
        )
        self._emit_submission(created_job, current_user, metadata)
        return created_job

    @asynccontextmanager
    async def _validated_direct_file(self, blob_url, filename, user_id, limit_bytes, *, duration_hint=None):
        def enforce_size(size):
            if size > limit_bytes:
                raise ApplicationError(
                    f"File too large. Maximum allowed size is {limit_bytes // (1024 * 1024)} MB.",
                    ErrorCode.INVALID_INPUT,
                    status_code=413,
                )

        try:
            blob_size, blob_etag = await self.storage_service.get_blob_size_and_etag(blob_url)
            enforce_size(blob_size)
            await self._acquire_upload_slot(user_id)
            tmp_dir = None
            tmp_path = None
            try:
                tmp_dir = tempfile.mkdtemp(prefix="sonic_direct_upload_")
                tmp_path = self._build_temp_upload_path(filename=filename, tmp_dir=tmp_dir)
                total_bytes = 0
                with open(tmp_path, "wb") as temp_file:
                    async for chunk in self.storage_service.stream_blob_content(
                        blob_url, etag=blob_etag
                    ):
                        total_bytes += len(chunk)
                        enforce_size(total_bytes)
                        temp_file.write(chunk)
                if total_bytes != blob_size:
                    raise ApplicationError(
                        "Uploaded file changed during validation.",
                        ErrorCode.INVALID_INPUT,
                        status_code=409,
                    )
                self._validate_saved_upload(tmp_path=tmp_path, limit_bytes=limit_bytes)
                # Persist these validated bytes under a server-owned location.
                duration = await asyncio.to_thread(self._audio_duration_metadata, filename, tmp_path, duration_hint)
                yield tmp_path, total_bytes, duration
            finally:
                if tmp_dir is not None:
                    self._cleanup_temp_upload(tmp_path, tmp_dir)
                self._release_upload_slot()
        except FileNotFoundError as exc:
            raise ResourceNotFoundError(
                "Uploaded blob",
                blob_url,
                {"reason": "The SAS token may have expired."},
            ) from exc
        except ResourceModifiedError as exc:
            raise ApplicationError(
                "Uploaded file changed during validation.",
                ErrorCode.INVALID_INPUT,
                status_code=409,
            ) from exc

    async def upload_job_file(
        self,
        *,
        file: UploadFile,
        current_user: Dict[str, Any],
        prompt_category_id: Optional[str],
        prompt_subcategory_id: Optional[str],
        pre_session_form_data: Optional[str],
        recording_consent: Optional[Dict[str, Any]] = None,
        teams_event_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        user_id = current_user.get("id")
        await validate_prompt_template_usage(
            prompt_catalog=self.prompt_catalog,
            current_user=current_user,
            prompt_subcategory_id=prompt_subcategory_id,
            prompt_category_id=prompt_category_id,
            pre_session_form_data=pre_session_form_data,
        )

        safe_filename = self._safe_filename(file.filename, user_id)
        tmp_dir = tempfile.mkdtemp(prefix="sonic_upload_")
        tmp_path = self._build_temp_upload_path(filename=safe_filename, tmp_dir=tmp_dir)
        acquired_slot = False

        try:
            await self._acquire_upload_slot(user_id)
            acquired_slot = True
            self._save_upload(file=file, tmp_path=tmp_path, user_id=user_id)
            self._validate_saved_upload(tmp_path=tmp_path)
            metadata = self._build_multipart_metadata(
                prompt_category_id=prompt_category_id,
                prompt_subcategory_id=prompt_subcategory_id,
                pre_session_form_data=pre_session_form_data,
                filename=safe_filename,
                tmp_path=tmp_path,
                recording_consent=recording_consent,
                current_user=current_user,
            )
            metadata.update(teams_source_metadata(teams_event_id))
            from ...core.telemetry import trace_metadata
            metadata["telemetry_context"] = trace_metadata()

            created_job = await self.job_service.upload_and_create_job(
                tmp_path,
                safe_filename,
                current_user,
                metadata=metadata,
            )
            file_size_bytes = self._get_file_size_for_analytics(tmp_path)
            self._schedule_job_created_tracking(
                created_job=created_job,
                user_id=user_id,
                filename=safe_filename,
                metadata=metadata,
                upload_method="multipart",
                file_size_bytes=file_size_bytes,
            )
            self._emit_submission(created_job, current_user, metadata)
            return created_job
        finally:
            if acquired_slot:
                self._release_upload_slot()
            self._cleanup_temp_upload(tmp_path, tmp_dir)

    @staticmethod
    def _emit_submission(job, current_user, metadata):
        from ...core.telemetry import emit_feature
        source = "teams" if metadata.get("teams_event_id") or metadata.get("source") == "teams" else "recording" if (metadata.get("recording_settings") or {}).get("capture_mode") else "upload"
        dimensions = {"job_id": job.get("id"), "template_id": metadata.get("prompt_subcategory_id"), "source": source, "milestone": "accepted"}
        emit_feature("submission", "succeeded", user_id=current_user.get("id"), **dimensions)
        if source == "teams" and os.getenv("VITE_ENABLE_TEAMS_RECORDINGS", "false").lower() == "true":
            emit_feature("teams_import", "succeeded", user_id=current_user.get("id"), **dimensions)

    def _safe_filename(self, filename: Optional[str], user_id: Optional[str]) -> str:
        suffix = (user_id or "unknown")[:8]
        return FileUtils.sanitize_upload_filename(filename, fallback_stem=f"upload_{suffix}")

    def _build_temp_upload_path(self, *, filename: str, tmp_dir: str) -> str:
        try:
            return FileUtils.build_temp_upload_path(filename, tmp_dir)
        except ValueError as exc:
            raise ValidationError("Invalid filename", field="filename") from exc

    def _build_direct_metadata(
        self,
        *,
        prompt_category_id: Optional[str],
        prompt_subcategory_id: Optional[str],
        pre_session_form_data: Optional[Dict[str, Any]],
        audio_duration_seconds: Optional[float],
        audio_duration_minutes: Optional[float],
        recording_settings: Optional[Dict[str, Any]],
        recording_consent: Optional[Dict[str, Any]],
        current_user: Dict[str, Any],
    ) -> Dict[str, Any]:
        metadata: Dict[str, Any] = {}
        if prompt_category_id:
            metadata["prompt_category_id"] = prompt_category_id
        if prompt_subcategory_id:
            metadata["prompt_subcategory_id"] = prompt_subcategory_id
        if pre_session_form_data:
            metadata["pre_session_form_data"] = pre_session_form_data
        if audio_duration_seconds is not None:
            metadata["audio_duration_seconds"] = audio_duration_seconds
            if audio_duration_minutes is None:
                metadata["audio_duration_minutes"] = float(audio_duration_seconds) / 60.0
        if audio_duration_minutes is not None:
            metadata["audio_duration_minutes"] = audio_duration_minutes
        if recording_settings:
            metadata["recording_settings"] = recording_settings
        consent_metadata = build_recording_consent_metadata(recording_consent, current_user)
        if consent_metadata:
            metadata["recording_consent"] = consent_metadata
        return metadata

    def _build_multipart_metadata(
        self,
        *,
        prompt_category_id: Optional[str],
        prompt_subcategory_id: Optional[str],
        pre_session_form_data: Optional[str],
        filename: str,
        tmp_path: str,
        recording_consent: Optional[Dict[str, Any]],
        current_user: Dict[str, Any],
    ) -> Dict[str, Any]:
        metadata: Dict[str, Any] = {}
        if prompt_category_id:
            metadata["prompt_category_id"] = prompt_category_id
        if prompt_subcategory_id:
            metadata["prompt_subcategory_id"] = prompt_subcategory_id
        if pre_session_form_data:
            try:
                metadata["pre_session_form_data"] = json.loads(pre_session_form_data)
            except json.JSONDecodeError as exc:
                logger.warning(
                    "upload_pre_session_form_data_parse_failed",
                    error=str(exc),
                    data_length=len(pre_session_form_data),
                )
                metadata["pre_session_form_data"] = pre_session_form_data

        metadata.update(self._audio_duration_metadata(filename, tmp_path))
        consent_metadata = build_recording_consent_metadata(recording_consent, current_user)
        if consent_metadata:
            metadata["recording_consent"] = consent_metadata
        return metadata

    async def _acquire_upload_slot(self, user_id: Optional[str]) -> None:
        try:
            await asyncio.wait_for(self.upload_semaphore.acquire(), timeout=0.01)
        except asyncio.TimeoutError:
            logger.warning(
                "upload_concurrency_limit_reached",
                user_id=user_id,
                concurrency_limit=UPLOAD_CONCURRENCY_LIMIT,
            )
            raise ApplicationError(
                "Too many concurrent uploads, try again later.",
                ErrorCode.QUOTA_EXCEEDED,
                status_code=429,
            )

    def _release_upload_slot(self) -> None:
        self.upload_semaphore.release()

    def _save_upload(self, *, file: UploadFile, tmp_path: str, user_id: Optional[str]) -> None:
        try:
            FileUtils.save_upload_to_temp(file, tmp_path, max_bytes=MAX_FILE_SIZE_BYTES)
        except FileUtils.UploadTooLargeError as exc:
            logger.warning("upload_rejected_too_large", user_id=user_id, error=str(exc))
            raise ApplicationError(str(exc), ErrorCode.INVALID_INPUT, status_code=413) from exc

    def _validate_saved_upload(self, *, tmp_path: str, limit_bytes: int | None = None) -> None:
        is_valid, message = FileUtils.validate_upload_file(
            tmp_path,
            max_size_mb=(limit_bytes if limit_bytes is not None else MAX_FILE_SIZE_BYTES) // (1024 * 1024),
        )
        if not is_valid:
            logger.warning(
                "upload_file_validation_rejected",
                extension=os.path.splitext(tmp_path)[1].lower(),
                reason=message,
            )
            raise ValidationError(message, field="filename")

    @staticmethod
    def _audio_duration_metadata(filename: str, tmp_path: str, duration_hint: float | None = None) -> dict[str, float]:
        if FileUtils.get_extension(filename) not in FileUtils.AUDIO_EXTENSIONS:
            return {}
        seconds = FileUtils.get_audio_duration(tmp_path) or duration_hint
        if seconds is None:
            return {}
        return {"audio_duration_seconds": seconds, "audio_duration_minutes": seconds / 60}

    def _schedule_job_created_tracking(
        self,
        *,
        created_job: Dict[str, Any],
        user_id: Optional[str],
        filename: str,
        metadata: Dict[str, Any],
        upload_method: str,
        file_size_bytes: int,
    ) -> None:
        async def _track() -> None:
            try:
                analytics_meta = {
                    "has_file": True,
                    "file_size_bytes": file_size_bytes,
                    "prompt_category_id": metadata.get("prompt_category_id"),
                    "prompt_subcategory_id": metadata.get("prompt_subcategory_id"),
                    "job_status": created_job.get("status"),
                    "file_name": filename,
                    "file_extension": os.path.splitext(filename)[1].lstrip("."),
                    "upload_method": upload_method,
                }
                if created_job.get("audio_duration_seconds") is not None:
                    analytics_meta["audio_duration_seconds"] = created_job.get("audio_duration_seconds")
                if created_job.get("audio_duration_minutes") is not None:
                    analytics_meta["audio_duration_minutes"] = created_job.get("audio_duration_minutes")

                await self.analytics_service.track_job_event(
                    job_id=created_job.get("id"),
                    user_id=user_id,
                    event_type="job_created",
                    metadata=analytics_meta,
                )
            except UPLOAD_BEST_EFFORT_ERRORS:
                logger.exception(
                    "upload_analytics_tracking_failed",
                    user_id=user_id,
                    job_id=created_job.get("id"),
                    upload_method=upload_method,
                )

        asyncio.create_task(_track())

    def _get_file_size_for_analytics(self, tmp_path: str) -> int:
        try:
            return os.path.getsize(tmp_path)
        except (OSError, IOError) as exc:
            logger.debug(
                "upload_analytics_file_size_unavailable",
                tmp_path=tmp_path,
                error_type=type(exc).__name__,
            )
            return 0

    def _cleanup_temp_upload(self, tmp_path: str, tmp_dir: str) -> None:
        try:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)
            if tmp_dir and os.path.exists(tmp_dir):
                os.rmdir(tmp_dir)
        except OSError as exc:
            logger.warning("upload_temp_cleanup_failed", tmp_dir=tmp_dir, error=str(exc))
