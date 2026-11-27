"""Extract document text or resume Speech transcription for one uploaded file.

Each call performs one activity step. Waiting on Speech returns to the durable
orchestrator; it does not hold a Function worker open between status checks.
"""

from datetime import datetime, timedelta
import json
from urllib.parse import quote

from core.failure_reason import SUBMISSION_UNCONFIRMED
from azure.cosmos.exceptions import CosmosHttpResponseError
from jobs.file_progress import CheckpointContention, FileProgress
from jobs.job_records import CosmosServiceError, ProcessingClaimLost
from transcripts.file_types import get_file_type
from transcripts.speakers import enrich_transcript
from transcripts.vocabulary import transcription_phrases
from blob_files import is_recording_blob_url


SPEECH_PROCESSING_TIMEOUT = timedelta(hours=5)
DEFINITE_SUBMISSION_REJECTIONS = {400, 401, 403, 413, 415, 422, 429}


class PrepareFileText:
    def __init__(
        self,
        *,
        cosmos,
        config,
        storage,
        document_text_extractor,
        speech,
        get_analysis_model,
    ):
        self.cosmos = cosmos
        self.config = config
        self.storage = storage
        self.document_text_extractor = document_text_extractor
        self.speech = speech
        self.get_analysis_model = get_analysis_model

    def prepare_file_text(self, command):
        checkpoints = FileProgress(self.cosmos, command)
        try:
            claim_token, file, outcome = checkpoints.claim_file()
            if file is None:
                return outcome
            try:
                with checkpoints.maintain_claim(claim_token):
                    return self._prepare_claimed_file(checkpoints, claim_token, file)
            except (CosmosServiceError, CosmosHttpResponseError, CheckpointContention):
                raise
            except Exception as exc:
                # A failure belongs to this file. Successful siblings remain usable.
                latest = checkpoints.get_file(checkpoints.read_current_job())
                checkpoints.release_file_claim(
                    claim_token,
                    status="processing_failed",
                    failure=checkpoints.interruption_reason(latest, exc),
                )
                return "processing_failed"
        except ProcessingClaimLost:
            try:
                file = checkpoints.get_file(checkpoints.read_current_job())
            except ProcessingClaimLost:
                return "cancelled"
            # A replacement claim can still be preparing the winning text.
            return (
                "waiting"
                if file["status"] in {"uploaded", "processing"}
                else file["status"]
            )

    def _prepare_claimed_file(self, checkpoints, claim_token, file):
        file_path = file["file_path"]
        if not is_recording_blob_url(file_path, self.config):
            raise ValueError("Invalid source reference")
        extension = "." + file["file_name"].rsplit(".", 1)[-1].lower()
        if get_file_type(extension) == "audio":
            if file.get("fast_result_path"):
                path = file["fast_result_path"]
                if not is_recording_blob_url(path, self.config):
                    raise ValueError("Invalid saved Speech result")
                payload = json.loads(self.storage.download_text_from_blob(path))
                text = self.speech.get_results({"fast_api": True, "result": payload})
            elif not file.get("speech_job_id"):
                return self._submit_transcription(checkpoints, claim_token, file)
            else:
                text = self._read_transcription_if_ready(checkpoints, claim_token, file)
                if text is None:
                    checkpoints.release_file_claim(claim_token)
                    return "waiting"
        else:
            text = self.document_text_extractor.process_file(file_path, extension)

        self._store_file_text(checkpoints, claim_token, file, text)
        return "processed"

    def _submit_transcription(self, checkpoints, claim_token, file):
        if file.get("speech_submission_started"):
            return self._record_unconfirmed_submission(checkpoints, claim_token)

        job = checkpoints.read_current_job()
        template_id = job.get("prompt_subcategory_id")
        template = self.cosmos.get_prompt_metadata(template_id) if template_id else {}
        session = job.get("pre_session_form_data")
        hints = transcription_phrases(
            template or {}, session if isinstance(session, dict) else {}
        )
        started_at = checkpoints.now().isoformat()
        checkpoints.save_file_checkpoint(
            claim_token, speech_submission_started=started_at
        )
        try:
            submission = self.speech.submit_transcription_job(
                file["file_path"],
                file_size_bytes=file.get("file_size_bytes"),
                audio_duration_minutes=file.get("audio_duration_minutes"),
                phrase_hints=hints,
            )
        except Exception as exc:
            # A lost response may follow an accepted, paid Speech request. Only a
            # definite rejection proves that it is safe to permit resubmission.
            if getattr(exc, "status_code", None) in DEFINITE_SUBMISSION_REJECTIONS:
                checkpoints.save_file_checkpoint(
                    claim_token, speech_submission_started=None
                )
                raise
            return self._record_unconfirmed_submission(checkpoints, claim_token)

        if isinstance(submission, dict):
            result_path = self._save_artifact(
                checkpoints,
                claim_token,
                "transcription.json",
                json.dumps(submission["result"], ensure_ascii=False),
            )
            checkpoints.save_file_checkpoint(claim_token, fast_result_path=result_path)
            self._store_file_text(
                checkpoints, claim_token, file, self.speech.get_results(submission)
            )
            return "processed"
        checkpoints.release_file_claim(
            claim_token, speech_job_id=submission, speech_started_at=started_at
        )
        return "waiting"

    @staticmethod
    def _record_unconfirmed_submission(checkpoints, claim_token):
        checkpoints.release_file_claim(
            claim_token,
            status="processing_failed",
            failure=SUBMISSION_UNCONFIRMED.copy(),
        )
        return "processing_failed"

    def _read_transcription_if_ready(self, checkpoints, claim_token, file):
        started_at = datetime.fromisoformat(file["speech_started_at"])
        response = self.speech.poll_batch(file["speech_job_id"])
        status = str(response.get("status", "")).lower()
        if status == "failed":
            checkpoints.save_file_checkpoint(claim_token, speech_terminal_failure=True)
            # The classifier publishes safe explanations, never provider payloads.
            provider_error = (
                response.get("properties", {}).get("error")
                or response.get("error")
                or "Speech processing failed"
            )
            raise ValueError(str(provider_error))
        if status != "succeeded":
            if checkpoints.now() - started_at > SPEECH_PROCESSING_TIMEOUT:
                raise ValueError("Speech processing deadline exceeded")
            return None
        return self.speech.get_results(
            response,
            save_provider_result=lambda payload: self._save_artifact(
                checkpoints,
                claim_token,
                "transcription.json",
                json.dumps(payload, ensure_ascii=False),
            ),
        )

    def _store_file_text(self, checkpoints, claim_token, file, text):
        if not text.strip():
            raise ValueError("No readable text in source")
        job = checkpoints.read_current_job()
        template_id = job.get("prompt_subcategory_id")
        metadata = self.cosmos.get_prompt_metadata(template_id) if template_id else {}
        updates = {}
        if metadata and metadata.get("speaker_identification_enabled"):
            result = enrich_transcript(
                text,
                prompt_metadata=metadata,
                session_data=job.get("pre_session_form_data"),
                analysis_service=self.get_analysis_model(),
                model=self.config.speaker_identification_model,
                job_id=job["id"],
                correlation_id=checkpoints.command["generation"],
                log_prefix="file",
            )
            text = result.text
            updates["speaker_identification"] = result.speaker_identification
        text_path = self._save_artifact(checkpoints, claim_token, "source.txt", text)
        checkpoints.release_file_claim(
            claim_token,
            status="processed",
            text_path=text_path,
            failure=None,
            **updates,
        )

    def _save_artifact(self, checkpoints, claim_token, suffix, text):
        command = checkpoints.command
        blob_name = (
            f'{command["job_id"]}/{command["document_id"]}_'
            f'{command["generation"]}_{claim_token}___SYS___{suffix}'
        )
        text_path = (
            f'{self.config.storage_account_url}/'
            f'{self.config.storage_recordings_container}/{quote(blob_name, safe="/")}'
        )
        checkpoints.register_text_artifact(claim_token, text_path)
        self.storage.upload_text(
            container_name=self.config.storage_recordings_container,
            blob_name=blob_name,
            text_content=text,
        )
        try:
            checkpoints.ensure_file_claim(claim_token)
        except ProcessingClaimLost:
            self.storage.delete_candidate(text_path)
            raise
        return text_path
