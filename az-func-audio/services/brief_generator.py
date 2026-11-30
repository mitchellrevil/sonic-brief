"""Generate and publish briefs for initial uploads and reanalysis."""

from __future__ import annotations

import uuid
from copy import deepcopy
from typing import Any, Dict, Optional, Tuple

from analysis.templates import get_prompt_inference_settings, safe_get_prompt_text
from analysis.write_analysis import write_analysis
from core.contracts import (
    BriefOutcomeStatus,
    BriefRequest,
    BriefResult,
    PipelineMode,
    ReanalysisOptions,
)
from core.errors import (
    ClaimLostError,
    PermanentPipelineError,
    TransientPipelineError,
    classify_error,
    explain_failure,
)
from core.job_status import JobStatus
from core.logging import get_logger, redact
from core.telemetry import emit_feature, opaque_id
from storage.artifact_store import ArtifactStore
from storage.job_store import JobStore
from transcripts.speakers import enrich_transcript
from usage import emit_processing_outcome

logger = get_logger(__name__)

REANALYSIS_CLONE_FIELDS = (
    "documents",
    "analysis_evidence_path",
    "processing_workflow",
    "source",
    "teams_event_id",
    "transcription_revision",
    "speaker_identification",
    "pre_session_form_data",
    "audio_duration_seconds",
    "audio_duration_minutes",
)


def emit_reanalysis_outcome(
    options: ReanalysisOptions, *, job_id: str, stage: str
) -> None:
    """Emit adoption telemetry for a completed or failed reanalysis operation."""
    metadata = options.telemetry_context
    action_id = opaque_id(metadata.get("action_id")) if isinstance(metadata, dict) else None
    emit_feature(
        "reprocessing",
        stage,
        user_id=options.user_id,
        action_id=action_id or options.operation_id,
        operation_id=options.operation_id,
        job_id=job_id,
        initiator=options.initiator,
        milestone="completed",
    )


class BriefGenerator:
    """Generate and publish a brief for either an initial upload or a reanalysis."""

    def __init__(
        self,
        *,
        job_store: JobStore,
        artifact_store: ArtifactStore,
        config: Any,
        model_client: Any,
    ) -> None:
        self.job_store = job_store
        self.artifact_store = artifact_store
        self.config = config
        self.model = model_client

    async def generate_and_publish(self, request: BriefRequest) -> BriefResult:
        """Run brief generation, returning structured terminal outcomes or raising transient errors."""
        try:
            if request.mode == PipelineMode.REANALYSIS:
                return await self._run_reanalysis(request)
            return await self._run_initial(request)
        except ClaimLostError:
            return BriefResult(status=BriefOutcomeStatus.CANCELLED)
        except PermanentPipelineError as exc:
            return BriefResult(status=BriefOutcomeStatus.FAILED, failure=exc.failure)
        except TransientPipelineError:
            raise
        except Exception as exc:
            classified = classify_error(exc)
            if isinstance(classified, TransientPipelineError):
                raise classified from exc
            return BriefResult(
                status=BriefOutcomeStatus.FAILED, failure=classified.failure
            )

    # ------------------------------------------------------------------
    # Initial upload publication
    # ------------------------------------------------------------------

    async def _run_initial(self, request: BriefRequest) -> BriefResult:
        job = self.job_store.read_active_job(request.job_id, request.generation)
        if not request.evidence_chunk or not request.evidence_chunk.artifact:
            raise PermanentPipelineError(
                explain_failure("Saved evidence is missing"),
                message="Saved evidence is missing",
            )
        if not request.transcript_ref:
            raise PermanentPipelineError(
                explain_failure("Saved transcript is missing"),
                message="Saved transcript is missing",
            )

        template_id = job["prompt_subcategory_id"]
        template, settings = get_prompt_inference_settings(
            self.job_store,
            template_id,
            job_id=job["id"],
            correlation_id=request.generation,
            logger=logger,
        )
        prompt_text = self.job_store.get_prompts(template_id)
        if not prompt_text:
            raise PermanentPipelineError(
                explain_failure("No prompts found"),
                message="No prompts found",
            )

        evidence_text = self.artifact_store.read_run_artifact(
            request.job_id, request.generation, request.evidence_chunk.artifact
        )
        try:
            markdown = await write_analysis(
                evidence_text,
                prompt_text=prompt_text,
                template=template,
                settings=settings,
                config=self.config,
                model_client=self.model,
                session_data=job.get("pre_session_form_data"),
            )
        except Exception as exc:
            error_type = type(exc).__name__
            # Restrict provider metadata to known labels. Never export response bodies.
            code = getattr(exc, "code", None)
            if code in ("integer_below_min_value", "invalid_value", "unsupported_parameter",
                        "context_length_exceeded", "content_filter", "invalid_request_error"):
                error_type += "." + code
            param = getattr(exc, "param", None)
            if param in ("max_output_tokens", "temperature", "top_p", "reasoning.effort", "text.verbosity"):
                error_type += "." + param
            fields = {"error.type": error_type}
            status = getattr(exc, "status_code", None)
            if isinstance(status, int):
                fields["http.response.status_code"] = status
            logger.error(
                "file_analysis_publish.failed",
                job_id=request.job_id,
                stage="generate_analysis",
                **fields,
            )
            classified = classify_error(exc)
            if isinstance(classified, TransientPipelineError):
                raise classified from exc
            return BriefResult(
                status=BriefOutcomeStatus.FAILED,
                failure=dict(
                    code="analysis_generation_failed",
                    reason="The files were prepared, but Sonic could not generate the analysis.",
                    retryable=True,
                    next_action="Retry the analysis once. If it fails again, contact support with the job ID.",
                ),
            )

        analysis_ref = self.artifact_store.save_run_artifact(
            job_id=request.job_id,
            generation=request.generation,
            suffix="analysis.md",
            content=markdown,
        )
        finished = self.job_store.now().isoformat()
        speaker_metadata: Dict[str, Any] = {}
        if len(job["documents"]) == 1 and job["documents"][0].get(
            "speaker_identification"
        ):
            speaker_metadata["speaker_identification"] = job["documents"][0][
                "speaker_identification"
            ]

        readable_transcript = (
            job["documents"][0]["text_path"]
            if len(job["documents"]) == 1
            else self.artifact_store.run_artifact_url(
                request.job_id, request.generation, request.transcript_ref
            )
        )
        evidence_url = self.artifact_store.run_artifact_url(
            request.job_id, request.generation, request.evidence_chunk.artifact
        )
        analysis_url = self.artifact_store.run_artifact_url(
            request.job_id, request.generation, analysis_ref
        )

        self.job_store.publish_initial_brief(
            request.job_id,
            request.generation,
            status=JobStatus.COMPLETED,
            transcription_file_path=readable_transcript,
            transcription_revision=job.get("transcription_revision") or finished,
            analysis_evidence_path=evidence_url,
            analysis_file_path=analysis_url,
            analysis_text=None,
            analysis_attempts=[],
            analysis_latest_attempt=1,
            analysis_provider=settings["analysis_provider"],
            analysis_completed_at=finished,
            analysis_in_progress=False,
            failure=None,
            error_message=None,
            **speaker_metadata,
        )
        emit_processing_outcome(job, job["id"], "succeeded")
        return BriefResult(
            status=BriefOutcomeStatus.COMPLETED,
            output_job_id=job["id"],
            attempt_number=1,
        )

    # ------------------------------------------------------------------
    # Reanalysis publication (shares write_analysis + template resolution)
    # ------------------------------------------------------------------

    async def _run_reanalysis(self, request: BriefRequest) -> BriefResult:
        options = request.reanalysis
        if options is None:
            raise PermanentPipelineError(
                explain_failure("Reanalysis options are required"),
                message="Reanalysis options are required",
            )

        job_id = request.job_id
        correlation_id = options.correlation_id
        operation_id = options.operation_id

        # Preserve committed outcomes and honour final-delivery aborts on redelivery.
        existing_operation = self._read_reanalysis_operation(operation_id)
        if existing_operation is not None:
            op_status = str(existing_operation.get("status") or "")
            if op_status == "succeeded":
                return BriefResult(
                    status=BriefOutcomeStatus.COMPLETED,
                    output_job_id=str(existing_operation.get("output_job_id") or job_id),
                    attempt_number=existing_operation.get("analysis_attempt_number"),
                )
            if op_status in {"failed", "enqueue_failed"}:
                return BriefResult(status=BriefOutcomeStatus.CANCELLED)

        logger.info(
            "reprocess.request_received",
            correlation_id=correlation_id,
            job_id=job_id,
            prompt_subcategory_id=options.prompt_subcategory_id,
            create_new_job=options.create_new_job,
        )

        job = self.job_store.get_job_by_id(job_id)
        if not job:
            raise PermanentPipelineError(
                explain_failure(f"Job {job_id} not found"),
                message=f"Job {job_id} not found",
            )

        # If a prior attempt already committed this operation's brief to the target job
        # before crashing, return that committed result instead of re-invoking the LLM.
        committed = self._find_committed_reanalysis(job, options)
        if committed is not None:
            output_job_id, attempt_number = committed
            if options.create_new_job:
                self._restore_original_job_completed(
                    job_id, output_job_id, correlation_id=correlation_id
                )
            return BriefResult(
                status=BriefOutcomeStatus.COMPLETED,
                output_job_id=output_job_id,
                attempt_number=attempt_number,
            )

        original_subcategory = job.get("prompt_subcategory_id")
        original_category = job.get("prompt_category_id")
        target_subcategory = options.prompt_subcategory_id or original_subcategory
        if not target_subcategory:
            raise PermanentPipelineError(
                explain_failure("prompt_subcategory_id is required"),
                message="prompt_subcategory_id is required",
            )
        target_category = options.prompt_category_id or original_category

        transcription_text = self._load_reanalysis_text(
            job, correlation_id=correlation_id, job_id=job_id
        )
        if not transcription_text:
            raise PermanentPipelineError(
                explain_failure("Recording lacks transcription for reprocessing"),
                message="Recording lacks transcription for reprocessing",
            )

        original_prompt = safe_get_prompt_text(
            self.job_store,
            original_subcategory,
            correlation_id=correlation_id,
            job_id=job_id,
            logger=logger,
        )
        target_prompt = safe_get_prompt_text(
            self.job_store,
            target_subcategory,
            correlation_id=correlation_id,
            job_id=job_id,
            logger=logger,
        )
        resolved_prompt = self._resolve_prompt_text(original_prompt, target_prompt)
        if not resolved_prompt:
            raise PermanentPipelineError(
                explain_failure("No prompts found for reprocessing"),
                message="Failed to resolve prompt text for reprocessing",
            )

        template, settings = get_prompt_inference_settings(
            self.job_store,
            target_subcategory,
            correlation_id=correlation_id,
            job_id=job_id,
            logger=logger,
            log_prefix="reprocess.",
        )
        analysis_provider = settings["analysis_provider"]
        analysis_started_at = self.job_store.now().isoformat()
        self._mark_analysis_started(
            job_id, analysis_started_at, correlation_id=correlation_id
        )

        transcript_updates: Dict[str, Any] = {}
        if not job.get("documents"):
            enriched = enrich_transcript(
                transcription_text,
                prompt_metadata=template,
                session_data=job.get("pre_session_form_data"),
                analysis_service=self.model,
                model=getattr(self.config, "speaker_identification_model", "gpt-5.6-luna"),
                job_id=job_id,
                correlation_id=correlation_id,
                log_prefix="reprocess",
            )
            if enriched.speaker_identification is not None:
                transcript_updates["speaker_identification"] = enriched.speaker_identification
            if enriched.text != transcription_text:
                # Never overwrite the original job's transcript when cloning or reprocessing.
                transcript_updates["transcription_file_path"] = (
                    self.artifact_store.save_reanalysis_text(
                        source_file_path=job.get("file_path", job_id),
                        operation_id=operation_id,
                        content=enriched.text,
                        is_transcript=True,
                    )
                )
                transcript_updates["transcription_revision"] = (
                    self.job_store.now().isoformat()
                )
                if job.get("text_content"):
                    transcript_updates["text_content"] = enriched.text
            transcription_text = enriched.text

        markdown = await write_analysis(
            transcription_text,
            prompt_text=resolved_prompt,
            template=template,
            settings=settings,
            config=self.config,
            model_client=self.model,
            session_data=job.get("pre_session_form_data"),
            original_prompt=original_prompt,
            instructions=options.instructions,
        )

        # Re-check operation state before committing in case a final queue timeout aborted it.
        latest_operation = self._read_reanalysis_operation(operation_id)
        if latest_operation is not None and str(latest_operation.get("status") or "") in {
            "failed",
            "enqueue_failed",
        }:
            return BriefResult(status=BriefOutcomeStatus.CANCELLED)

        analysis_blob_url = self.artifact_store.save_reanalysis_text(
            source_file_path=job.get("file_path", job_id),
            operation_id=operation_id,
            content=markdown,
            is_transcript=False,
        )

        target_job, new_job_created = self._build_target_job(
            job,
            options=options,
            target_category=target_category,
            target_subcategory=target_subcategory,
        )
        if new_job_created:
            target_job = self.job_store.create_job_if_missing(target_job)

        completed_at = self.job_store.now().isoformat()
        analysis_attempt = {
            "analysis_file_path": analysis_blob_url,
            "created_at": completed_at,
            "analysis_instructions": options.instructions,
            "prompt_category_id": target_category,
            "prompt_subcategory_id": target_subcategory,
            "original_prompt_category_id": original_category,
            "original_prompt_subcategory_id": original_subcategory,
            "created_by": "reprocess",
            "analysis_provider": analysis_provider,
            "reprocess_operation_id": operation_id,
        }
        target_job, attempt_number = self.job_store.commit_reanalysis_result(
            str(target_job["id"]),
            job_updates={
                **transcript_updates,
                "analysis_file_path": analysis_blob_url,
                "analysis_started_at": analysis_started_at,
                "analysis_completed_at": completed_at,
                "analysis_in_progress": False,
                "analysis_instructions": options.instructions,
                "analysis_provider": analysis_provider,
                "status": JobStatus.COMPLETED,
                "prompt_category_id": target_category,
                "prompt_subcategory_id": target_subcategory,
                "updated_at": completed_at,
            },
            analysis_attempt=analysis_attempt,
        )

        if options.create_new_job:
            self._restore_original_job_completed(
                job_id, target_job["id"], correlation_id=correlation_id
            )

        logger.info(
            "reprocess.completed",
            correlation_id=correlation_id,
            job_id=target_job["id"],
            attempt_number=attempt_number,
            analysis_blob_url=redact(analysis_blob_url, keep=60),
            new_job_created=new_job_created,
            analysis_provider=analysis_provider or "config default",
        )
        return BriefResult(
            status=BriefOutcomeStatus.COMPLETED,
            output_job_id=str(target_job["id"]),
            attempt_number=attempt_number,
        )

    def _read_reanalysis_operation(self, operation_id: str) -> Optional[Dict[str, Any]]:
        getter = getattr(self.job_store, "get_reanalysis_operation", None)
        if not callable(getter):
            return None
        record = getter(operation_id)
        return record if isinstance(record, dict) else None

    def _find_committed_reanalysis(
        self, job: Dict[str, Any], options: ReanalysisOptions
    ) -> Optional[Tuple[str, Optional[int]]]:
        operation_id = options.operation_id
        if not operation_id:
            return None
        candidate_job = job
        if options.create_new_job:
            target_id = str(
                uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"sonic-brief:reprocess-output:{operation_id}",
                )
            )
            fetched = self.job_store.get_job_by_id(target_id)
            if not isinstance(fetched, dict):
                return None
            candidate_job = fetched
        attempts = candidate_job.get("analysis_attempts")
        if not isinstance(attempts, list):
            return None
        for attempt in attempts:
            if (
                isinstance(attempt, dict)
                and attempt.get("reprocess_operation_id") == operation_id
            ):
                return str(candidate_job["id"]), attempt.get("attempt")
        return None

    def _load_reanalysis_text(
        self, job: Dict[str, Any], *, correlation_id: str, job_id: str
    ) -> Optional[str]:
        if job.get("documents") and job.get("analysis_evidence_path"):
            return self.artifact_store.blobs.download_text_from_blob(
                job["analysis_evidence_path"]
            )
        text_content = job.get("text_content")
        if text_content or not job.get("transcription_file_path"):
            return text_content
        try:
            return self.artifact_store.blobs.download_text_from_blob(
                job["transcription_file_path"]
            )
        except Exception as exc:
            logger.exception(
                "reprocess.transcription_download_failed",
                correlation_id=correlation_id,
                job_id=job_id,
            )
            raise TransientPipelineError(
                explain_failure("Failed to download transcription file"),
                message="Failed to download transcription file",
            ) from exc

    @staticmethod
    def _resolve_prompt_text(
        original_prompt: Optional[str], target_prompt: Optional[str]
    ) -> Optional[str]:
        resolved = target_prompt or original_prompt
        if (
            target_prompt
            and original_prompt
            and target_prompt.strip() == original_prompt.strip()
        ):
            return original_prompt
        return resolved

    def _mark_analysis_started(
        self, job_id: str, started_at: str, *, correlation_id: str
    ) -> None:
        try:
            self.job_store.update_job_status(
                job_id,
                JobStatus.ANALYSING,
                analysis_started_at=started_at,
                analysis_in_progress=True,
            )
        except Exception:
            logger.warning(
                "reprocess.mark_analysis_started_failed",
                correlation_id=correlation_id,
                job_id=job_id,
                exc_info=True,
            )

    def _restore_original_job_completed(
        self, job_id: str, new_job_id: str, *, correlation_id: str
    ) -> None:
        try:
            self.job_store.update_job_status(
                job_id,
                JobStatus.COMPLETED,
                analysis_in_progress=False,
                updated_at=self.job_store.now().isoformat(),
            )
            logger.info(
                "reprocess.original_job_completed",
                correlation_id=correlation_id,
                original_job_id=job_id,
                new_job_id=new_job_id,
            )
        except Exception as exc:
            logger.warning(
                "reprocess.original_job_completion_failed",
                correlation_id=correlation_id,
                job_id=job_id,
                error=str(exc),
                error_type=type(exc).__name__,
                exc_info=True,
            )

    def _build_target_job(
        self,
        job: Dict[str, Any],
        *,
        options: ReanalysisOptions,
        target_category: Optional[str],
        target_subcategory: str,
    ) -> Tuple[Dict[str, Any], bool]:
        if not options.create_new_job:
            return job, False

        new_job_id = (
            str(
                uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"sonic-brief:reprocess-output:{options.operation_id}",
                )
            )
            if options.operation_id
            else str(uuid.uuid4())
        )
        cloned = {
            "id": new_job_id,
            "type": "job",
            "created_at": self.job_store.now().isoformat(),
            "user_id": options.user_id or job.get("user_id"),
            "user_email": options.user_email or job.get("user_email"),
            "file_name": job.get("file_name"),
            "file_path": job.get("file_path"),
            "displayname": options.displayname
            or job.get("displayname")
            or job.get("file_name"),
            "status": JobStatus.COMPLETED,
            "transcription_file_path": job.get("transcription_file_path"),
            "analysis_file_path": None,
            "analysis_attempts": [],
            "prompt_category_id": target_category,
            "prompt_subcategory_id": target_subcategory,
            "created_by_reprocess_job": job.get("id"),
            **{
                key: deepcopy(job[key])
                for key in REANALYSIS_CLONE_FIELDS
                if key in job
            },
        }
        return cloned, True
