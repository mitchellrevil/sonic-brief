"""Extract document text or submit/poll Azure Speech transcription for one source.

Each call executes one bounded activity step so waiting on Speech releases the
worker thread back to the Durable orchestrator.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Optional

from azure.cosmos.exceptions import CosmosHttpResponseError

from core.contracts import SourceOutcome, SourcePollInput, SourceStepResult
from core.errors import (
    CheckpointContentionError,
    ClaimLostError,
    CosmosServiceError,
    SUBMISSION_UNCONFIRMED,
)
from core.logging import get_logger
from core.job_status import DocumentStatus
from storage.artifact_store import ArtifactStore
from storage.job_store import JobStore, interruption_reason
from transcripts.file_types import get_file_type
from transcripts.speakers import enrich_transcript
from transcripts.vocabulary import transcription_phrases

logger = get_logger(__name__)

SPEECH_PROCESSING_TIMEOUT = timedelta(hours=5)
DEFINITE_SUBMISSION_REJECTIONS = {400, 401, 403, 413, 415, 422, 429}


class SourceExtractor:
    """Own single-step extraction and Speech polling for one uploaded source."""

    def __init__(
        self,
        *,
        job_store: JobStore,
        artifact_store: ArtifactStore,
        config: Any,
        document_extractor: Any,
        speech: Any,
        get_analysis_model: Callable[[], Any],
    ) -> None:
        self.job_store = job_store
        self.artifact_store = artifact_store
        self.config = config
        self.document_extractor = document_extractor
        self.speech = speech
        self.get_analysis_model = get_analysis_model

    def extract_step(self, request: SourcePollInput) -> SourceStepResult:
        """Execute one bounded extraction/polling step for a single source."""
        job_id = request.job_id
        generation = request.generation
        source_id = request.source_id

        try:
            claim_token, source, immediate_status = self.job_store.claim_source(
                job_id, generation, source_id
            )
            if source is None:
                return self._map_document_status(immediate_status)

            try:
                with self.job_store.lease_source(
                    job_id, generation, source_id, claim_token
                ):
                    return self._process_claimed_source(
                        request, claim_token, source
                    )
            except (CosmosServiceError, CosmosHttpResponseError, CheckpointContentionError):
                raise
            except Exception as exc:
                # A failure belongs to this source; successful siblings remain usable.
                latest_job = self.job_store.read_active_job(job_id, generation)
                latest_source = self.job_store.get_source(latest_job, source_id)
                failure = interruption_reason(latest_source, exc)
                if failure["code"] == "unknown":
                    logger.warning(
                        "file_preparation_failed", job_id=job_id,
                        document_id=source_id, error_type=type(exc).__name__,
                    )
                self.job_store.release_source_claim(
                    job_id,
                    generation,
                    source_id,
                    claim_token,
                    status=DocumentStatus.PROCESSING_FAILED,
                    failure=failure,
                )
                return SourceStepResult(status=SourceOutcome.FAILED, failure=failure)

        except ClaimLostError:
            try:
                active_job = self.job_store.read_active_job(job_id, generation)
                source = self.job_store.get_source(active_job, source_id)
            except ClaimLostError:
                return SourceStepResult(status=SourceOutcome.CANCELLED)
            if source["status"] in DocumentStatus.pending_extraction_states():
                return SourceStepResult(status=SourceOutcome.WAITING)
            return self._map_document_status(source["status"], source.get("failure"))

    @staticmethod
    def _map_document_status(
        status: Optional[str], failure: Optional[Dict[str, Any]] = None
    ) -> SourceStepResult:
        if status == DocumentStatus.PROCESSED:
            return SourceStepResult(status=SourceOutcome.READY)
        if status == "waiting":
            return SourceStepResult(status=SourceOutcome.WAITING)
        if status == DocumentStatus.PROCESSING_FAILED:
            return SourceStepResult(status=SourceOutcome.FAILED, failure=failure)
        return SourceStepResult(status=SourceOutcome.CANCELLED)

    def _process_claimed_source(
        self,
        request: SourcePollInput,
        claim_token: str,
        source: Dict[str, Any],
    ) -> SourceStepResult:
        file_path = source["file_path"]
        self.artifact_store.validate_recording_url(file_path, label="source reference")
        extension = "." + source["file_name"].rsplit(".", 1)[-1].lower()

        if get_file_type(extension) == "audio":
            if source.get("fast_result_path"):
                path = source["fast_result_path"]
                self.artifact_store.validate_recording_url(
                    path, label="saved Speech result"
                )
                payload = json.loads(
                    self.artifact_store.blobs.download_text_from_blob(path)
                )
                text = self.speech.get_results({"fast_api": True, "result": payload})
            elif not source.get("speech_job_id"):
                return self._submit_transcription(request, claim_token, source)
            else:
                text = self._poll_transcription(request, claim_token, source)
                if text is None:
                    self.job_store.release_source_claim(
                        request.job_id,
                        request.generation,
                        request.source_id,
                        claim_token,
                    )
                    return SourceStepResult(status=SourceOutcome.WAITING)
        else:
            text = self.document_extractor.process_file(file_path, extension)

        self._store_extracted_text(request, claim_token, text)
        return SourceStepResult(status=SourceOutcome.READY)

    def _submit_transcription(
        self,
        request: SourcePollInput,
        claim_token: str,
        source: Dict[str, Any],
    ) -> SourceStepResult:
        job_id = request.job_id
        generation = request.generation
        source_id = request.source_id

        if source.get("speech_submission_started"):
            return self._record_unconfirmed_submission(request, claim_token)

        job = self.job_store.read_active_job(job_id, generation)
        template_id = job.get("prompt_subcategory_id")
        template = self.job_store.get_prompt_metadata(template_id) if template_id else {}
        session = job.get("pre_session_form_data")
        hints = transcription_phrases(
            template or {}, session if isinstance(session, dict) else {}
        )
        started_at = self.job_store.now().isoformat()
        self.job_store.save_source_checkpoint(
            job_id,
            generation,
            source_id,
            claim_token,
            speech_submission_started=started_at,
        )

        try:
            submission = self.speech.submit_transcription_job(
                source["file_path"],
                file_size_bytes=source.get("file_size_bytes"),
                audio_duration_minutes=source.get("audio_duration_minutes"),
                phrase_hints=hints,
            )
        except Exception as exc:
            # Only a definite HTTP rejection proves Speech did not accept a paid job.
            if getattr(exc, "status_code", None) in DEFINITE_SUBMISSION_REJECTIONS:
                self.job_store.save_source_checkpoint(
                    job_id,
                    generation,
                    source_id,
                    claim_token,
                    speech_submission_started=None,
                )
                raise
            return self._record_unconfirmed_submission(request, claim_token)

        if isinstance(submission, dict):
            result_path = self.artifact_store.save_source_artifact(
                job_id=job_id,
                generation=generation,
                source_id=source_id,
                claim_token=claim_token,
                suffix="transcription.json",
                text=json.dumps(submission["result"], ensure_ascii=False),
            )
            self.job_store.save_source_checkpoint(
                job_id,
                generation,
                source_id,
                claim_token,
                fast_result_path=result_path,
            )
            self._store_extracted_text(
                request, claim_token, self.speech.get_results(submission)
            )
            return SourceStepResult(status=SourceOutcome.READY)

        self.job_store.release_source_claim(
            job_id,
            generation,
            source_id,
            claim_token,
            speech_job_id=submission,
            speech_started_at=started_at,
        )
        return SourceStepResult(status=SourceOutcome.WAITING)

    def _record_unconfirmed_submission(
        self, request: SourcePollInput, claim_token: str
    ) -> SourceStepResult:
        failure = SUBMISSION_UNCONFIRMED.copy()
        self.job_store.release_source_claim(
            request.job_id,
            request.generation,
            request.source_id,
            claim_token,
            status=DocumentStatus.PROCESSING_FAILED,
            failure=failure,
        )
        return SourceStepResult(status=SourceOutcome.FAILED, failure=failure)

    def _poll_transcription(
        self,
        request: SourcePollInput,
        claim_token: str,
        source: Dict[str, Any],
    ) -> Optional[str]:
        started_at = datetime.fromisoformat(source["speech_started_at"])
        response = self.speech.poll_batch(source["speech_job_id"])
        status = str(response.get("status", "")).lower()
        if status == "failed":
            self.job_store.save_source_checkpoint(
                request.job_id,
                request.generation,
                request.source_id,
                claim_token,
                speech_terminal_failure=True,
            )
            provider_error = (
                response.get("properties", {}).get("error")
                or response.get("error")
                or "Speech processing failed"
            )
            raise ValueError(str(provider_error))
        if status != "succeeded":
            if self.job_store.now() - started_at > SPEECH_PROCESSING_TIMEOUT:
                raise ValueError("Speech processing deadline exceeded")
            return None
        return self.speech.get_results(
            response,
            save_provider_result=lambda payload: self.artifact_store.save_source_artifact(
                job_id=request.job_id,
                generation=request.generation,
                source_id=request.source_id,
                claim_token=claim_token,
                suffix="transcription.json",
                text=json.dumps(payload, ensure_ascii=False),
            ),
        )

    def _store_extracted_text(
        self,
        request: SourcePollInput,
        claim_token: str,
        text: str,
    ) -> None:
        if not text.strip():
            raise ValueError("No readable text in source")

        job_id = request.job_id
        generation = request.generation
        source_id = request.source_id
        job = self.job_store.read_active_job(job_id, generation)
        template_id = job.get("prompt_subcategory_id")
        metadata = self.job_store.get_prompt_metadata(template_id) if template_id else {}
        updates: Dict[str, Any] = {}
        if metadata and metadata.get("speaker_identification_enabled"):
            result = enrich_transcript(
                text,
                prompt_metadata=metadata,
                session_data=job.get("pre_session_form_data"),
                analysis_service=self.get_analysis_model(),
                model=self.config.speaker_identification_model,
                job_id=job["id"],
                correlation_id=generation,
                log_prefix="file",
            )
            text = result.text
            updates["speaker_identification"] = result.speaker_identification

        text_path = self.artifact_store.save_source_artifact(
            job_id=job_id,
            generation=generation,
            source_id=source_id,
            claim_token=claim_token,
            suffix="source.txt",
            text=text,
        )
        self.job_store.release_source_claim(
            job_id,
            generation,
            source_id,
            claim_token,
            status=DocumentStatus.PROCESSED,
            text_path=text_path,
            failure=None,
            **updates,
        )
