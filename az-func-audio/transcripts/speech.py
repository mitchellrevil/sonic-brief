"""Hybrid Azure Speech transcription service."""

from __future__ import annotations

import json
import mimetypes
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from typing import Any, Callable, Dict, Iterable, Optional, Tuple
from urllib.parse import unquote, urlparse

import requests
from azure.storage.blob import BlobServiceClient
from azure.core.exceptions import AzureError

from config import AppConfig
from core.logging import get_logger
from transcripts.formatting import TimedText, group_timed_text, timed_phrase_parts


logger = get_logger(__name__)

TIMESTAMP_PARSE_ERRORS = (ValueError, TypeError, OverflowError)


class TranscriptionAPI(Enum):
    """Azure Speech API types used by this service."""

    FAST = "fast"
    BATCH = "batch"


class TranscriptionServiceError(Exception):
    """Raised when transcription submission, polling, or parsing fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        retry_after_seconds: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


TRANSCRIPTION_ERRORS = (TranscriptionServiceError, AzureError, RuntimeError, ValueError, TypeError, OSError)


@dataclass(frozen=True)
class TranscriptSegment:
    """Normalized transcript segment produced by either Speech API."""

    text: str
    speaker: Optional[str] = None
    timestamp: Optional[str] = None
    confidence: Optional[float] = None
    end_timestamp: Optional[str] = None


class SpeechTranscription:
    """Route audio to Fast or Batch Speech APIs and normalize the results."""

    FAST_API_MAX_DURATION_SECONDS = 7200
    FAST_API_MAX_FILE_SIZE_BYTES = 300 * 1024 * 1024
    FAST_API_VERSION = "2025-10-15"
    FAST_REQUEST_TIMEOUT = 300
    BATCH_SUBMISSION_TIMEOUT = 30
    STATUS_REQUEST_TIMEOUT = 30
    RESULT_REQUEST_TIMEOUT = 60

    def __init__(
        self,
        config: AppConfig,
        credential: Any = None,
        storage_service: Any = None,
        storage_credential: Any = None,
    ) -> None:
        self.config = config
        self.logger = logger
        self.storage_service = storage_service
        self.session = requests.Session()
        self.speech_key = getattr(config, "speech_key", None)
        self.storage_credential = (
            getattr(config, "storage_account_key", None)
            or storage_credential
            or credential
        )

        if self.speech_key:
            self.credential = None
        elif credential is not None:
            self.credential = credential
        else:
            try:
                from azure.identity import DefaultAzureCredential

                self.credential = DefaultAzureCredential()
            except (ImportError, ModuleNotFoundError):
                self.credential = None

        speech_endpoint = getattr(config, "speech_endpoint", None)
        if not speech_endpoint:
            raise ValueError("AZURE_SPEECH_ENDPOINT must be configured")

        base_endpoint = speech_endpoint.rstrip("/")
        self.batch_endpoint = f"{base_endpoint}/speechtotext/v3.2"
        self.fast_endpoint = f"{base_endpoint}/speechtotext/transcriptions:transcribe"
        speech_resource = urlparse(base_endpoint).netloc or base_endpoint

        self.fast_api_enabled = bool(getattr(config, "enable_fast_transcription", True))
        self.mai_transcribe_2_enabled = bool(getattr(config, "enable_mai_transcribe_2", False))
        self.locale = getattr(config, "speech_transcription_locale", None) or "en-GB"
        self.max_speakers = int(getattr(config, "speech_max_speakers", 10))
        self.fast_duration_threshold_minutes = min(
            float(getattr(config, "fast_transcription_duration_threshold_minutes", 120)),
            self.FAST_API_MAX_DURATION_SECONDS / 60,
        )
        self.fast_submission_max_attempts = max(
            1,
            int(getattr(config, "fast_transcription_max_attempts", 3)),
        )
        self.fast_retry_base_seconds = max(
            0.0,
            float(getattr(config, "fast_transcription_retry_base_seconds", 2.0)),
        )
        self.fast_retry_max_seconds = max(
            self.fast_retry_base_seconds,
            float(getattr(config, "fast_transcription_retry_max_seconds", 60.0)),
        )

        self.logger.info(
            "transcription_service_initialized",
            speech_resource=speech_resource,
            fast_api_enabled=self.fast_api_enabled,
            mai_transcribe_2_enabled=self.mai_transcribe_2_enabled,
            locale=self.locale,
            max_speakers=self.max_speakers,
            fast_duration_threshold_minutes=self.fast_duration_threshold_minutes,
            fast_submission_max_attempts=self.fast_submission_max_attempts,
            fast_retry_base_seconds=self.fast_retry_base_seconds,
            fast_retry_max_seconds=self.fast_retry_max_seconds,
        )

    def _get_auth_token(self) -> str:
        """Acquire a bearer token for Azure Speech."""
        if self.credential is None:
            raise TranscriptionServiceError("Azure credential is not available")

        try:
            token = self.credential.get_token(
                "https://cognitiveservices.azure.com/.default"
            )
        except TRANSCRIPTION_ERRORS as exc:
            raise TranscriptionServiceError(
                f"Failed to acquire authentication token: {exc}"
            ) from exc

        return token.token

    def _get_headers(self, api_type: TranscriptionAPI) -> Dict[str, str]:
        if self.speech_key:
            headers = {"Ocp-Apim-Subscription-Key": self.speech_key}
        else:
            token = self._get_auth_token()
            headers = {"Authorization": f"Bearer {token}"}
        if api_type == TranscriptionAPI.BATCH:
            headers["Content-Type"] = "application/json"
        return headers

    def _parse_blob_url(self, blob_url: str) -> Tuple[str, str, str]:
        parsed = urlparse(blob_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise TranscriptionServiceError(f"Invalid blob URL: {blob_url}")

        path = parsed.path.lstrip("/")
        container_name, separator, blob_name = path.partition("/")
        if not separator or not container_name or not blob_name:
            raise TranscriptionServiceError(f"Invalid blob URL: {blob_url}")

        return parsed.netloc.split(".")[0], container_name, unquote(blob_name)

    def _get_blob_file_size(self, blob_url: str) -> Optional[int]:
        try:
            account_name, container_name, blob_name = self._parse_blob_url(blob_url)
            blob_service_client = BlobServiceClient(
                account_url=f"https://{account_name}.blob.core.windows.net",
                credential=self.storage_credential,
            )
            blob_client = blob_service_client.get_blob_client(
                container=container_name,
                blob=blob_name,
            )
            return blob_client.get_blob_properties().size
        except TRANSCRIPTION_ERRORS as exc:
            self.logger.warning(
                "transcription_blob_size_lookup_failed",
                blob_url=blob_url[:120],
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return None

    def _download_audio_from_blob(self, blob_url: str) -> bytes:
        try:
            account_name, container_name, blob_name = self._parse_blob_url(blob_url)
            blob_service_client = BlobServiceClient(
                account_url=f"https://{account_name}.blob.core.windows.net",
                credential=self.storage_credential,
            )
            blob_client = blob_service_client.get_blob_client(
                container=container_name,
                blob=blob_name,
            )
            return blob_client.download_blob().readall()
        except TRANSCRIPTION_ERRORS as exc:
            raise TranscriptionServiceError(f"Failed to download audio: {exc}") from exc

    def _extract_error_message(self, response: requests.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return response.text.strip() or response.reason

        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                message = error.get("message") or error.get("code")
                if message:
                    return str(message)
            message = payload.get("message")
            if message:
                return str(message)

        return json.dumps(payload)[:500]

    @staticmethod
    def _get_retry_after_seconds(response: requests.Response) -> Optional[float]:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass

        retry_after_ms = response.headers.get("x-ms-retry-after-ms")
        if retry_after_ms:
            try:
                return max(0.0, float(retry_after_ms) / 1000)
            except ValueError:
                pass

        return None

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        operation: str,
        headers: Optional[Dict[str, str]] = None,
        timeout: int,
        expected_statuses: Iterable[int],
        **kwargs: Any,
    ) -> Dict[str, Any]:
        try:
            response = self.session.request(
                method=method,
                url=url,
                headers=headers,
                timeout=timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise TranscriptionServiceError(f"Failed to {operation}: {exc}") from exc

        if response.status_code not in set(expected_statuses):
            detail = self._extract_error_message(response)
            raise TranscriptionServiceError(
                f"Failed to {operation}: HTTP {response.status_code} - {detail}",
                status_code=response.status_code,
                retry_after_seconds=self._get_retry_after_seconds(response),
            )

        try:
            return response.json()
        except ValueError as exc:
            raise TranscriptionServiceError(
                f"Failed to {operation}: response was not valid JSON"
            ) from exc

    def _download_result_json(
        self,
        result_url: str,
        auth_headers: Dict[str, str],
    ) -> Dict[str, Any]:
        try:
            return self._request_json(
                "GET",
                result_url,
                operation="download transcription result",
                headers=None,
                timeout=self.RESULT_REQUEST_TIMEOUT,
                expected_statuses=(200,),
            )
        except TranscriptionServiceError as exc:
            message = str(exc)
            if "HTTP 401" not in message and "HTTP 403" not in message:
                raise

        return self._request_json(
            "GET",
            result_url,
            operation="download transcription result",
            headers=auth_headers,
            timeout=self.RESULT_REQUEST_TIMEOUT,
            expected_statuses=(200,),
        )

    def determine_api(
        self,
        blob_url: str,
        file_size_bytes: Optional[int] = None,
        audio_duration_minutes: Optional[float] = None,
    ) -> Tuple[TranscriptionAPI, str]:
        if not self.fast_api_enabled:
            return TranscriptionAPI.BATCH, "Fast API disabled via configuration"

        if file_size_bytes is None:
            file_size_bytes = self._get_blob_file_size(blob_url)

        if file_size_bytes is None:
            return (
                TranscriptionAPI.BATCH,
                "Blob size unavailable; using Batch API for reliability",
            )

        if file_size_bytes >= self.FAST_API_MAX_FILE_SIZE_BYTES:
            size_mb = file_size_bytes / (1024 * 1024)
            return (
                TranscriptionAPI.BATCH,
                f"File size ({size_mb:.2f} MB) exceeds Fast API limit",
            )

        if audio_duration_minutes is None:
            return (
                TranscriptionAPI.BATCH,
                "Audio duration unavailable; using Batch API for reliability",
            )

        if audio_duration_minutes >= self.fast_duration_threshold_minutes:
            return (
                TranscriptionAPI.BATCH,
                f"Audio duration ({audio_duration_minutes:.1f} mins) exceeds Fast API limit",
            )

        return (
            TranscriptionAPI.FAST,
            "Fast API eligible based on known file size and duration",
        )

    def _should_fallback_to_batch(self, error: Exception) -> bool:
        if isinstance(error, TranscriptionServiceError) and error.status_code == 429:
            return True

        message = str(error).lower()
        markers = (
            "duration",
            "too long",
            "file size",
            "content length",
            "413",
            "request entity too large",
            "without any recognized text",
        )
        return any(marker in message for marker in markers)

    def submit_transcription_job(
        self,
        blob_url: str,
        file_size_bytes: Optional[int] = None,
        audio_duration_minutes: Optional[float] = None,
        phrase_hints: Optional[list[str]] = None,
    ) -> str | dict:
        """Return a Batch request ID or a completed Fast result to save in this activity."""
        api_type, reason = self.determine_api(
            blob_url,
            file_size_bytes=file_size_bytes,
            audio_duration_minutes=audio_duration_minutes,
        )
        self.logger.info(
            "transcription_job_submitting",
            api_type=api_type.value,
            reason=reason,
            blob_url=blob_url[:120],
        )

        try:
            if api_type == TranscriptionAPI.FAST:
                if phrase_hints:
                    return self._submit_fast_transcription(blob_url, phrase_hints=phrase_hints)
                return self._submit_fast_transcription(blob_url)
            return self._submit_batch_transcription(blob_url)
        except TRANSCRIPTION_ERRORS as exc:
            if api_type == TranscriptionAPI.FAST and self._should_fallback_to_batch(exc):
                self.logger.warning(
                    "transcription_fast_submission_fallback_to_batch",
                    blob_url=blob_url[:120],
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
                return self._submit_batch_transcription(blob_url)
            raise

    def _submit_fast_transcription(
        self, blob_url: str, *, phrase_hints: Optional[list[str]] = None
    ) -> dict:
        audio_data = self._download_audio_from_blob(blob_url)
        headers = self._get_headers(TranscriptionAPI.FAST)
        definition = {
            "locales": [self.locale],
            "diarization": {"enabled": True},
            "profanityFilterMode": "None",
        }
        if self.mai_transcribe_2_enabled:
            definition["enhancedMode"] = {
                "enabled": True,
                "model": "MAI-Transcribe-2",
                "modelOptions": {"timestamps": "word", "transcribeStyle": "verbatim"},
            }
        else:
            # MAI supports diarisation but rejects the standard model's speaker limit.
            definition["diarization"]["maxSpeakers"] = self.max_speakers
        if phrase_hints:
            definition["phraseList"] = {"phrases": phrase_hints}
        filename = os.path.basename(urlparse(blob_url).path) or "audio"
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        files = {
            "audio": (filename, audio_data, content_type),
            "definition": (None, json.dumps(definition), "application/json"),
        }

        for attempt in range(1, self.fast_submission_max_attempts + 1):
            try:
                result_data = self._request_json(
                    "POST",
                    f"{self.fast_endpoint}?api-version={self.FAST_API_VERSION}",
                    operation="submit fast transcription",
                    headers=headers,
                    timeout=self.FAST_REQUEST_TIMEOUT,
                    expected_statuses=(200,),
                    files=files,
                )
                break
            except TranscriptionServiceError as exc:
                if (
                    not self._is_retryable_fast_submission_error(exc)
                    or attempt == self.fast_submission_max_attempts
                ):
                    raise

                delay_seconds = self._fast_retry_delay_seconds(exc, attempt)
                self.logger.warning(
                    "transcription_fast_submission_retry_scheduled",
                    attempt=attempt,
                    max_attempts=self.fast_submission_max_attempts,
                    delay_seconds=f"{delay_seconds:.2f}",
                    server_retry_after_seconds=exc.retry_after_seconds,
                    status_code=exc.status_code,
                    transport_error_type=(
                        type(exc.__cause__).__name__ if exc.__cause__ else None
                    ),
                )
                time.sleep(delay_seconds)

        self._require_transcript(
            self._format_fast_transcription(result_data),
            "Fast transcription",
        )
        return {"status": "Succeeded", "fast_api": True, "result": result_data}

    @staticmethod
    def _is_retryable_fast_submission_error(error: TranscriptionServiceError) -> bool:
        if error.status_code in (429, 500, 502, 503, 504):
            return True
        # _request_json preserves the original transport exception as its cause.
        # Missing status alone also covers malformed JSON, which is not retried.
        return isinstance(
            error.__cause__,
            (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError),
        )

    def _fast_retry_delay_seconds(
        self,
        error: TranscriptionServiceError,
        attempt: int,
    ) -> float:
        if error.retry_after_seconds is not None:
            return min(error.retry_after_seconds, self.fast_retry_max_seconds)

        backoff = min(
            self.fast_retry_base_seconds * (2 ** (attempt - 1)),
            self.fast_retry_max_seconds,
        )
        jitter_ceiling = min(backoff * 0.25, self.fast_retry_max_seconds - backoff)
        if jitter_ceiling <= 0:
            return backoff
        return backoff + random.uniform(0, jitter_ceiling)

    def _submit_batch_transcription(self, blob_url: str) -> str:
        content_url = blob_url
        if self.storage_service is not None:
            try:
                content_url = self.storage_service.generate_sas_url(blob_url)
            except TRANSCRIPTION_ERRORS as exc:
                self.logger.warning(
                    "transcription_batch_sas_generation_failed",
                    blob_url=blob_url[:120],
                    error=str(exc),
                    error_type=type(exc).__name__,
                )

        payload = {
            "contentUrls": [content_url],
            "locale": self.locale,
            "displayName": f"Transcription_{time.strftime('%Y%m%d_%H%M%S')}",
            "properties": {
                "diarizationEnabled": True,
                "speakers": {"minCount": 1, "maxCount": self.max_speakers},
                "profanityFilterMode": "None",
                "wordLevelTimestampsEnabled": True,
                "displayFormWordLevelTimestampsEnabled": True,
            },
        }
        headers = self._get_headers(TranscriptionAPI.BATCH)
        response_data = self._request_json(
            "POST",
            f"{self.batch_endpoint}/transcriptions",
            operation="submit batch transcription",
            headers=headers,
            timeout=self.BATCH_SUBMISSION_TIMEOUT,
            expected_statuses=(200, 201, 202),
            json=payload,
        )

        transcription_url = response_data.get("self")
        if not transcription_url:
            raise TranscriptionServiceError(
                "Failed to submit batch transcription: missing job URL in response"
            )
        return transcription_url.rstrip("/").split("/")[-1]

    def poll_batch(self, transcription_id: str) -> Dict[str, Any]:
        """Read one status snapshot, allowing Durable timers to own the wait."""
        return self._request_json(
            "GET",
            f"{self.batch_endpoint}/transcriptions/{transcription_id}",
            operation="check batch transcription status",
            headers=self._get_headers(TranscriptionAPI.BATCH),
            timeout=self.STATUS_REQUEST_TIMEOUT,
            expected_statuses=(200,),
        )

    def _select_batch_result_urls(self, files_data: Dict[str, Any]) -> list[str]:
        values = files_data.get("values") or []
        if not values:
            raise TranscriptionServiceError("No transcription files were returned")

        preferred: list[str] = []
        fallback: list[str] = []
        for entry in values:
            content_url = entry.get("links", {}).get("contentUrl")
            if not content_url:
                continue

            kind = str(entry.get("kind") or "").lower()
            name = str(entry.get("name") or "").lower()
            if kind == "transcription" or name == "transcription.json":
                preferred.append(content_url)
            elif "transcription" in name and "report" not in name:
                preferred.append(content_url)
            else:
                fallback.append(content_url)

        urls = preferred or fallback
        if not urls:
            raise TranscriptionServiceError(
                "Transcription files did not contain a downloadable result"
            )
        return urls

    def _require_transcript(self, transcript: str, source: str) -> str:
        normalized = transcript.strip()
        if not normalized:
            raise TranscriptionServiceError(
                f"{source} completed without any recognized text"
            )
        return normalized

    def get_results(
        self, status_data: Dict[str, Any], *,
        save_provider_result: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> str:
        if status_data.get("fast_api"):
            result_data = status_data.get("result") or {}
            transcript = self._require_transcript(
                self._format_fast_transcription(result_data), "Fast transcription"
            )
            if save_provider_result is not None:
                save_provider_result(result_data)
            return transcript

        files_url = status_data.get("links", {}).get("files")
        if not files_url:
            raise TranscriptionServiceError("Files URL not found in batch status payload")

        headers = self._get_headers(TranscriptionAPI.BATCH)
        files_data = self._request_json(
            "GET",
            files_url,
            operation="retrieve transcription files",
            headers=headers,
            timeout=self.RESULT_REQUEST_TIMEOUT,
            expected_statuses=(200,),
        )

        errors: list[str] = []
        download_error = None
        for result_url in self._select_batch_result_urls(files_data):
            try:
                result_data = self._download_result_json(result_url, headers)
            except TranscriptionServiceError as exc:
                download_error = exc
                continue

            transcript = self._format_batch_transcription(result_data)
            if transcript.strip():
                if save_provider_result is not None:
                    save_provider_result(result_data)
                return transcript.strip()

            errors.append(f"{result_url} produced no transcript text")

        if download_error is not None:
            raise download_error
        detail = "; ".join(errors[:3]) if errors else "no result artifacts were usable"
        raise TranscriptionServiceError(
            f"Batch transcription completed without any recognized text: {detail}"
        )

    def _normalize_text_value(self, value: Any) -> str:
        if isinstance(value, str):
            return value.strip()
        return ""

    def _extract_text_from_words(self, payload: Dict[str, Any]) -> str:
        words = payload.get("words")
        if not isinstance(words, list):
            return ""

        word_texts = []
        for word in words:
            if not isinstance(word, dict):
                continue
            text = self._normalize_text_value(word.get("word") or word.get("text"))
            if text:
                word_texts.append(text)
        return " ".join(word_texts)

    def _extract_text(self, payload: Dict[str, Any]) -> str:
        for key in ("display", "text", "lexical", "itn", "maskedITN"):
            text = self._normalize_text_value(payload.get(key))
            if text:
                return text
        return self._extract_text_from_words(payload)

    def _extract_combined_text(self, phrases: Any) -> str:
        if not isinstance(phrases, list):
            return ""

        combined_lines = []
        for phrase in phrases:
            if not isinstance(phrase, dict):
                continue
            text = self._extract_text(phrase)
            if text:
                combined_lines.append(text)
        return "\n".join(combined_lines).strip()

    def _speaker_label(self, speaker: Any) -> Optional[str]:
        if speaker is None:
            return None

        label = str(speaker).strip()
        if not label:
            return None
        if label.lower().startswith("speaker"):
            return label
        return f"Speaker {label}"

    def _render_segments(self, segments: Iterable[TranscriptSegment]) -> str:
        segments = list(segments)
        has_speakers = any(self._speaker_label(segment.speaker) for segment in segments)
        formatted_lines = []
        current_speaker = None

        for segment in segments:
            speaker_label = self._speaker_label(segment.speaker)
            if has_speakers and speaker_label is None:
                speaker_label = "Speaker Unknown"
            if speaker_label and speaker_label != current_speaker:
                header = f"--- {speaker_label}"
                if segment.timestamp:
                    header += f" @ {segment.timestamp}"
                header += " ---"
                formatted_lines.append(header)
                current_speaker = speaker_label

            line = segment.text
            if segment.timestamp:
                line = f"[{segment.timestamp}] {line}"
            if segment.end_timestamp:
                line += f" [End: {segment.end_timestamp}]"
            if segment.confidence is not None and segment.confidence < 0.8:
                line = f"{line} [Confidence: {segment.confidence:.2f}]"

            if speaker_label:
                formatted_lines.append(f"  {line}")
            else:
                formatted_lines.append(line)

        return "\n".join(formatted_lines).strip()

    def _format_fast_transcription(self, results: Dict[str, Any]) -> str:
        parts = []
        for phrase in results.get("phrases") or []:
            if not isinstance(phrase, dict):
                continue

            text = self._extract_text(phrase)
            if not text:
                continue

            parts.extend(timed_phrase_parts(phrase, text, phrase.get("words")))

        if parts:
            return self._render_timed_parts(parts)

        for key in ("combinedPhrases", "combinedRecognizedPhrases"):
            transcript = self._extract_combined_text(results.get(key))
            if transcript:
                return transcript

        return ""

    def _render_timed_parts(self, parts: Iterable[TimedText]) -> str:
        return self._render_segments(
            TranscriptSegment(
                text=part.text,
                speaker=part.speaker,
                timestamp=self._ms_to_timestamp(part.start_ms) if part.start_ms is not None else None,
                end_timestamp=self._ms_to_timestamp(part.end_ms) if part.end_ms is not None else None,
                confidence=part.confidence,
            )
            for part in group_timed_text(parts)
        )

    def _format_batch_transcription(self, results: Dict[str, Any]) -> str:
        parts = []
        for phrase in results.get("recognizedPhrases") or []:
            if not isinstance(phrase, dict):
                continue

            nbest = phrase.get("nBest") or []
            best = nbest[0] if nbest and isinstance(nbest[0], dict) else phrase
            text = self._extract_text(best)
            if not text:
                continue

            normalized_phrase = {**phrase, "confidence": best.get("confidence")}
            words = best.get("displayWords") or best.get("words") or phrase.get("words")
            phrase_parts = timed_phrase_parts(normalized_phrase, text, words)
            if phrase_parts[0].start_ms is None:
                # Older batch responses use ambiguous numeric offsets. Retain the
                # existing conversion when no documented timing field is present.
                timestamp = self._extract_phrase_timestamp(phrase)
                if timestamp:
                    hours, minutes, seconds = map(float, timestamp.split(":"))
                    normalized_phrase["offsetMilliseconds"] = round((hours * 3600 + minutes * 60 + seconds) * 1000)
                    phrase_parts = timed_phrase_parts(normalized_phrase, text, words)
            parts.extend(phrase_parts)

        if parts:
            return self._render_timed_parts(parts)

        return self._extract_combined_text(results.get("combinedRecognizedPhrases"))

    def _extract_phrase_timestamp(self, phrase: Dict[str, Any]) -> Optional[str]:
        for key in ("offset", "startOffset", "startTime", "offsetInTicks"):
            if key not in phrase or phrase[key] is None:
                continue

            timestamp = self._coerce_timestamp(phrase[key], key)
            if timestamp:
                return timestamp

        nbest = phrase.get("nBest") or []
        best = nbest[0] if nbest and isinstance(nbest[0], dict) else {}
        words = best.get("words") or phrase.get("words") or []
        if not isinstance(words, list) or not words:
            return None

        first_word = words[0]
        if not isinstance(first_word, dict):
            return None

        for key in ("offset", "startOffset", "startTime", "offsetInTicks"):
            if key not in first_word or first_word[key] is None:
                continue

            timestamp = self._coerce_timestamp(first_word[key], key)
            if timestamp:
                return timestamp

        return None

    def _coerce_timestamp(self, value: Any, key: str = "") -> Optional[str]:
        if isinstance(value, str):
            iso_seconds = self._parse_iso_duration(value)
            if iso_seconds is not None:
                return self._secs_to_timestamp(iso_seconds)
            try:
                numeric_value = float(value)
            except ValueError:
                return None
            return self._numeric_timestamp_to_string(numeric_value, key)

        if isinstance(value, (int, float)):
            return self._numeric_timestamp_to_string(float(value), key)

        return None

    def _numeric_timestamp_to_string(self, value: float, key: str) -> str:
        lowered_key = key.lower()
        if "tick" in lowered_key:
            return self._ticks_to_timestamp(int(value))
        if lowered_key in {"offset", "startoffset"} and value >= 1_000_000_000:
            return self._secs_to_timestamp(value / 1_000_000_000)
        if value >= 100_000_000:
            return self._ticks_to_timestamp(int(value))
        if "millisecond" in lowered_key or value >= 1000:
            return self._ms_to_timestamp(int(value))
        return self._secs_to_timestamp(value)

    def _parse_iso_duration(self, duration_str: str) -> Optional[float]:
        match = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(\d+(?:\.\d+)?)S$", duration_str)
        if not match:
            return None

        hours = float(match.group(1)) if match.group(1) else 0.0
        minutes = float(match.group(2)) if match.group(2) else 0.0
        seconds = float(match.group(3))
        return hours * 3600 + minutes * 60 + seconds

    def _secs_to_timestamp(self, secs: float) -> str:
        try:
            td = timedelta(seconds=secs)
            total_seconds = int(td.total_seconds())
            hours = total_seconds // 3600
            minutes = (total_seconds % 3600) // 60
            seconds = total_seconds % 60
            milliseconds = int((td.total_seconds() - total_seconds) * 1000)
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}"
        except TIMESTAMP_PARSE_ERRORS:
            return "00:00:00.000"

    def _ms_to_timestamp(self, ms: int) -> str:
        try:
            hours, remainder = divmod(ms, 3_600_000)
            minutes, remainder = divmod(remainder, 60_000)
            seconds, milliseconds = divmod(remainder, 1000)
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}"
        except TIMESTAMP_PARSE_ERRORS:
            return "00:00:00.000"

    def _ticks_to_timestamp(self, ticks: int) -> str:
        try:
            return self._secs_to_timestamp(ticks / 10_000_000)
        except TIMESTAMP_PARSE_ERRORS:
            return "00:00:00.000"
