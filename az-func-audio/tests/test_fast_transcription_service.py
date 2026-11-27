"""Focused tests for the live hybrid transcription service."""

import json
from unittest.mock import Mock, patch

import pytest
import requests

from config import AppConfig
from transcripts.speech import (
    SpeechTranscription,
    TranscriptionAPI,
    TranscriptionServiceError,
)


def _mock_response(status_code: int, payload: dict, text: str = "") -> Mock:
    response = Mock()
    response.status_code = status_code
    response.headers = {}
    response.json.return_value = payload
    response.text = text or ""
    response.reason = text or ""
    return response


@pytest.fixture
def mock_config() -> Mock:
    config = Mock(spec=AppConfig)
    config.speech_endpoint = "https://speech-example.cognitiveservices.azure.com"
    config.speech_max_speakers = 10
    config.speech_transcription_locale = "en-GB"
    config.enable_fast_transcription = True
    config.fast_transcription_duration_threshold_minutes = 120
    config.fast_transcription_max_attempts = 3
    config.fast_transcription_retry_base_seconds = 2
    config.fast_transcription_retry_max_seconds = 60
    return config


@pytest.fixture
def mock_credential() -> Mock:
    credential = Mock()
    token = Mock()
    token.token = "test_token_12345"
    token.expires_on = 9999999999
    credential.get_token.return_value = token
    return credential


@pytest.fixture
def service(mock_config: Mock, mock_credential: Mock) -> SpeechTranscription:
    return SpeechTranscription(config=mock_config, credential=mock_credential)


@pytest.fixture
def service_fast_disabled(mock_config: Mock, mock_credential: Mock) -> SpeechTranscription:
    mock_config.enable_fast_transcription = False
    return SpeechTranscription(config=mock_config, credential=mock_credential)


class TestRouting:
    def test_uses_explicit_storage_credential_when_speech_uses_a_key(
        self,
        mock_config: Mock,
    ):
        mock_config.speech_key = "test-speech-key"
        mock_config.storage_account_key = None
        storage_credential = Mock()

        service = SpeechTranscription(
            config=mock_config,
            storage_credential=storage_credential,
        )

        assert service.credential is None
        assert service.storage_credential is storage_credential

    @patch("transcripts.speech.BlobServiceClient")
    def test_blob_size_lookup_uses_storage_credential(
        self,
        mock_blob_service_client: Mock,
        mock_config: Mock,
    ):
        mock_config.storage_account_key = None
        storage_credential = Mock()
        blob_client = mock_blob_service_client.return_value.get_blob_client.return_value
        blob_client.get_blob_properties.return_value.size = 1024
        service = SpeechTranscription(
            config=mock_config,
            storage_credential=storage_credential,
        )

        size = service._get_blob_file_size(
            "https://test.blob.core.windows.net/recordings/audio.wav"
        )

        assert size == 1024
        mock_blob_service_client.assert_called_once_with(
            account_url="https://test.blob.core.windows.net",
            credential=storage_credential,
        )

    def test_requires_ai_services_speech_endpoint(self, mock_config: Mock, mock_credential: Mock):
        mock_config.speech_endpoint = None

        with pytest.raises(ValueError, match="AZURE_SPEECH_ENDPOINT must be configured"):
            SpeechTranscription(config=mock_config, credential=mock_credential)

    def test_routes_to_batch_when_fast_disabled(self, service_fast_disabled: SpeechTranscription):
        api_type, reason = service_fast_disabled.determine_api(
            "https://test.blob.core.windows.net/recordings/audio.wav"
        )

        assert api_type == TranscriptionAPI.BATCH
        assert "disabled" in reason.lower()

    def test_routes_to_batch_when_size_unknown(self, service: SpeechTranscription):
        service._get_blob_file_size = Mock(return_value=None)

        api_type, reason = service.determine_api(
            "https://test.blob.core.windows.net/recordings/audio.wav"
        )

        assert api_type == TranscriptionAPI.BATCH
        assert "size unavailable" in reason.lower()

    def test_routes_to_batch_when_duration_missing(self, service: SpeechTranscription):
        api_type, reason = service.determine_api(
            "https://test.blob.core.windows.net/recordings/audio.wav",
            file_size_bytes=10 * 1024 * 1024,
        )

        assert api_type == TranscriptionAPI.BATCH
        assert "duration unavailable" in reason.lower()

    def test_routes_to_fast_when_size_and_duration_are_known_safe(self, service: SpeechTranscription):
        api_type, reason = service.determine_api(
            "https://test.blob.core.windows.net/recordings/audio.wav",
            file_size_bytes=10 * 1024 * 1024,
            audio_duration_minutes=15,
        )

        assert api_type == TranscriptionAPI.FAST
        assert "eligible" in reason.lower()


class TestServiceProvider:
    def test_passes_authenticated_storage_credential_to_transcription_service(self):
        import worker_dependencies

        config = Mock()
        storage_service = Mock()
        storage_service.credential = Mock()
        transcription_service = Mock()
        worker_dependencies.clear_client_cache()

        with patch.object(worker_dependencies, "get_config", return_value=config), patch.object(
            worker_dependencies,
            "get_blob_files",
            return_value=storage_service,
        ), patch.object(
            worker_dependencies,
            "SpeechTranscription",
            return_value=transcription_service,
        ) as service_class:
            result = worker_dependencies.get_speech()

        assert result is transcription_service
        service_class.assert_called_once_with(
            config=config,
            storage_service=storage_service,
            storage_credential=storage_service.credential,
        )
        worker_dependencies.clear_client_cache()


class TestSubmissionAndStatus:
    def test_headers_use_speech_key_when_configured(self, mock_config: Mock):
        mock_config.speech_key = "test-speech-key"
        service = SpeechTranscription(config=mock_config)

        headers = service._get_headers(TranscriptionAPI.FAST)

        assert headers == {"Ocp-Apim-Subscription-Key": "test-speech-key"}

    @pytest.mark.parametrize("mai_enabled", [False, True])
    @pytest.mark.parametrize("hints", [None, [], ["EHCP", "Athersley"]])
    def test_submit_fast_transcription_success(self, mock_config: Mock, mock_credential: Mock, mai_enabled: bool, hints):
        mock_config.enable_mai_transcribe_2 = mai_enabled
        service = SpeechTranscription(config=mock_config, credential=mock_credential)
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service.session.request = Mock(
            return_value=_mock_response(
                200,
                {
                    "phrases": [
                        {
                            "text": "Hello world",
                            "speaker": 1,
                            "offsetMilliseconds": 0,
                            "confidence": 0.95,
                        }
                    ]
                },
            )
        )

        status = service._submit_fast_transcription(
            "https://test.blob.core.windows.net/recordings/audio.wav", phrase_hints=hints
        )

        assert status["fast_api"] is True
        request_call = service.session.request.call_args
        assert request_call.kwargs["method"] == "POST"
        assert "api-version=2025-10-15" in request_call.kwargs["url"]
        assert request_call.kwargs["url"] == f"{service.fast_endpoint}?api-version=2025-10-15"
        definition = json.loads(request_call.kwargs["files"]["definition"][1])
        expected_definition = {
            "locales": ["en-GB"],
            "diarization": {"enabled": True},
            "profanityFilterMode": "None",
        }
        if mai_enabled:
            expected_definition["enhancedMode"] = {
                "enabled": True,
                "model": "MAI-Transcribe-2",
                "modelOptions": {"timestamps": "word", "transcribeStyle": "verbatim"},
            }
        else:
            expected_definition["diarization"]["maxSpeakers"] = 10
        if hints:
            expected_definition["phraseList"] = {"phrases": hints}
        assert definition == expected_definition
        assert service.get_results(status) == (
            "--- Speaker 1 @ 00:00:00.000 ---\n  [00:00:00.000] Hello world"
        )

    def test_submit_batch_transcription_success(self, service: SpeechTranscription):
        service.session.request = Mock(
            return_value=_mock_response(
                201,
                {
                    "self": "https://uksouth.cognitiveservices.azure.com/speechtotext/v3.2/transcriptions/abc123"
                },
            )
        )

        transcription_id = service._submit_batch_transcription(
            "https://test.blob.core.windows.net/recordings/audio.wav"
        )

        assert transcription_id == "abc123"
        properties = service.session.request.call_args.kwargs["json"]["properties"]
        assert properties["wordLevelTimestampsEnabled"] is True
        assert properties["displayFormWordLevelTimestampsEnabled"] is True
        payload = service.session.request.call_args.kwargs["json"]
        assert payload["locale"] == "en-GB"
        assert payload["properties"]["diarizationEnabled"] is True

    def test_submit_batch_transcription_uses_storage_sas_url(
        self,
        mock_config: Mock,
        mock_credential: Mock,
    ):
        storage_service = Mock()
        storage_service.generate_sas_url.return_value = (
            "https://test.blob.core.windows.net/recordings/audio.wav?sig=signed"
        )
        service = SpeechTranscription(
            config=mock_config,
            credential=mock_credential,
            storage_service=storage_service,
        )
        service.session.request = Mock(
            return_value=_mock_response(
                201,
                {
                    "self": "https://uksouth.cognitiveservices.azure.com/speechtotext/v3.2/transcriptions/abc123"
                },
            )
        )

        service._submit_batch_transcription(
            "https://test.blob.core.windows.net/recordings/audio.wav"
        )

        payload = service.session.request.call_args.kwargs["json"]
        assert payload["contentUrls"] == [
            "https://test.blob.core.windows.net/recordings/audio.wav?sig=signed"
        ]
        storage_service.generate_sas_url.assert_called_once_with(
            "https://test.blob.core.windows.net/recordings/audio.wav"
        )

class TestResults:
    def test_get_results_prefers_transcription_artifact(self, service: SpeechTranscription):
        files_response = _mock_response(
            200,
            {
                "values": [
                    {
                        "kind": "TranscriptionReport",
                        "name": "report.json",
                        "links": {"contentUrl": "https://example.com/report.json"},
                    },
                    {
                        "kind": "Transcription",
                        "name": "transcription.json",
                        "links": {"contentUrl": "https://example.com/transcription.json"},
                    },
                ]
            },
        )
        transcript_response = _mock_response(
            200,
            {
                "combinedRecognizedPhrases": [
                    {"display": "Hello, this is the transcript."}
                ]
            },
        )
        service.session.request = Mock(side_effect=[files_response, transcript_response])

        result = service.get_results({"links": {"files": "https://example.com/files"}})

        assert result == "Hello, this is the transcript."
        requested_urls = [call.kwargs["url"] for call in service.session.request.call_args_list]
        assert "https://example.com/report.json" not in requested_urls
        assert "https://example.com/transcription.json" in requested_urls

    def test_format_batch_transcription_falls_back_to_combined_text(self, service: SpeechTranscription):
        result = service._format_batch_transcription(
            {
                "recognizedPhrases": [{"nBest": [{"confidence": 0.92}]}],
                "combinedRecognizedPhrases": [
                    {"display": "Fallback transcript text"}
                ],
            }
        )

        assert result == "Fallback transcript text"

    def test_format_fast_transcription_falls_back_to_combined_text(self, service: SpeechTranscription):
        result = service._format_fast_transcription(
            {
                "phrases": [{"speaker": 1, "confidence": 0.95}],
                "combinedPhrases": [{"text": "Fallback fast transcript"}],
            }
        )

        assert result == "Fallback fast transcript"

    def test_get_results_raises_when_batch_transcript_is_empty(self, service: SpeechTranscription):
        files_response = _mock_response(
            200,
            {
                "values": [
                    {
                        "kind": "Transcription",
                        "name": "transcription.json",
                        "links": {"contentUrl": "https://example.com/transcription.json"},
                    }
                ]
            },
        )
        empty_transcript_response = _mock_response(
            200,
            {"recognizedPhrases": [], "combinedRecognizedPhrases": []},
        )
        service.session.request = Mock(
            side_effect=[files_response, empty_transcript_response]
        )

        with pytest.raises(TranscriptionServiceError, match="without any recognized text"):
            service.get_results({"links": {"files": "https://example.com/files"}})


class TestFallbackBehavior:
    @pytest.mark.parametrize("status_code", [500, 502, 503, 504])
    @patch("transcripts.speech.time.sleep")
    def test_fast_submission_recovers_from_server_error(
        self, mock_sleep: Mock, service: SpeechTranscription, status_code: int
    ):
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service.session.request = Mock(side_effect=[
            _mock_response(status_code, {"error": {"message": "Internal server error"}}),
            _mock_response(200, {"phrases": [{"text": "Recovered transcript"}]}),
        ])

        result = service.submit_transcription_job(
            "https://test.blob.core.windows.net/recordings/audio.wav",
            file_size_bytes=1024, audio_duration_minutes=1,
        )

        assert result["fast_api"] is True
        assert service.session.request.call_count == 2
        assert 2 <= mock_sleep.call_args.args[0] <= 2.5
        # The multipart audio remains replayable after the first request.
        for call in service.session.request.call_args_list:
            assert call.kwargs["files"]["audio"][1] == b"fake-audio"
        service._download_audio_from_blob.assert_called_once()

    @pytest.mark.parametrize("transport_error", [
        requests.ReadTimeout("read timeout=300"),
        requests.ConnectTimeout("connection timed out"),
        requests.ConnectionError("connection reset"),
        requests.exceptions.ChunkedEncodingError("incomplete response"),
    ])
    @patch("transcripts.speech.time.sleep")
    def test_fast_submission_recovers_from_transport_error(
        self, mock_sleep: Mock, service: SpeechTranscription, transport_error: Exception
    ):
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service.session.request = Mock(side_effect=[
            transport_error,
            _mock_response(200, {"phrases": [{"text": "Recovered transcript"}]}),
        ])

        assert service._submit_fast_transcription("https://example.com/audio.wav")["fast_api"] is True
        assert service.session.request.call_count == 2
        mock_sleep.assert_called_once()

    @pytest.mark.parametrize("failure", [
        _mock_response(500, {"error": {"message": "Internal server error"}}),
        requests.ReadTimeout("read timeout=300"),
    ])
    @patch("transcripts.speech.random.uniform", return_value=0)
    @patch("transcripts.speech.time.sleep")
    def test_fast_submission_stops_after_configured_attempts(
        self, mock_sleep: Mock, mock_jitter: Mock,
        service: SpeechTranscription, failure: object,
    ):
        service.fast_submission_max_attempts = 4
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service.session.request = Mock(side_effect=[failure] * 4)
        service._submit_batch_transcription = Mock()

        with pytest.raises(TranscriptionServiceError):
            service.submit_transcription_job(
                "https://example.com/audio.wav", file_size_bytes=1024, audio_duration_minutes=1,
            )

        assert service.session.request.call_count == 4
        assert [call.args[0] for call in mock_sleep.call_args_list] == [2, 4, 8]
        service._submit_batch_transcription.assert_not_called()

    @pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
    @patch("transcripts.speech.time.sleep")
    def test_fast_submission_does_not_retry_client_errors(
        self, mock_sleep: Mock, service: SpeechTranscription, status_code: int
    ):
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service.session.request = Mock(return_value=_mock_response(status_code, {}))

        with pytest.raises(TranscriptionServiceError):
            service._submit_fast_transcription("https://example.com/audio.wav")

        assert service.session.request.call_count == 1
        mock_sleep.assert_not_called()

    @patch("transcripts.speech.time.sleep")
    def test_fast_submission_does_not_retry_malformed_json(
        self, mock_sleep: Mock, service: SpeechTranscription,
    ):
        response = _mock_response(200, {})
        response.json.side_effect = ValueError("invalid JSON")
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service.session.request = Mock(return_value=response)

        with pytest.raises(TranscriptionServiceError, match="not valid JSON"):
            service._submit_fast_transcription("https://example.com/audio.wav")

        assert service.session.request.call_count == 1
        mock_sleep.assert_not_called()

    @patch("transcripts.speech.time.sleep")
    def test_fast_submission_honours_retry_after_before_succeeding(
        self,
        mock_sleep: Mock,
        service: SpeechTranscription,
    ):
        rate_limited = _mock_response(429, {"error": {"message": "Resource Exhausted"}})
        rate_limited.headers = {"Retry-After": "7"}
        succeeded = _mock_response(
            200,
            {"phrases": [{"text": "Recovered after throttling"}]},
        )
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service.session.request = Mock(side_effect=[rate_limited, succeeded])

        transcription_id = service.submit_transcription_job(
            "https://test.blob.core.windows.net/recordings/audio.wav",
            file_size_bytes=10 * 1024 * 1024,
            audio_duration_minutes=10,
        )

        assert transcription_id["fast_api"] is True
        assert service.session.request.call_count == 2
        mock_sleep.assert_called_once_with(7.0)

    @patch("transcripts.speech.time.sleep")
    def test_fast_submission_falls_back_to_batch_after_bounded_429_retries(
        self,
        mock_sleep: Mock,
        service: SpeechTranscription,
    ):
        rate_limited = _mock_response(429, {"error": {"message": "Resource Exhausted"}})
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service._submit_batch_transcription = Mock(return_value="batch789")
        service.session.request = Mock(return_value=rate_limited)

        transcription_id = service.submit_transcription_job(
            "https://test.blob.core.windows.net/recordings/audio.wav",
            file_size_bytes=10 * 1024 * 1024,
            audio_duration_minutes=10,
        )

        assert transcription_id == "batch789"
        assert service.session.request.call_count == 3
        assert mock_sleep.call_count == 2
        service._submit_batch_transcription.assert_called_once()

    def test_submit_transcription_job_falls_back_to_batch_on_fast_limit_error(
        self,
        service: SpeechTranscription,
    ):
        service._submit_fast_transcription = Mock(
            side_effect=TranscriptionServiceError("Audio duration too long")
        )
        service._submit_batch_transcription = Mock(return_value="batch789")

        transcription_id = service.submit_transcription_job(
            "https://test.blob.core.windows.net/recordings/audio.wav",
            file_size_bytes=10 * 1024 * 1024,
            audio_duration_minutes=10,
        )

        assert transcription_id == "batch789"

    def test_submit_transcription_job_falls_back_to_batch_when_fast_result_is_empty(
        self,
        service: SpeechTranscription,
    ):
        service._download_audio_from_blob = Mock(return_value=b"fake-audio")
        service._submit_batch_transcription = Mock(return_value="batch789")
        service.session.request = Mock(return_value=_mock_response(200, {"phrases": []}))

        transcription_id = service.submit_transcription_job(
            "https://test.blob.core.windows.net/recordings/audio.wav",
            file_size_bytes=10 * 1024 * 1024,
            audio_duration_minutes=10,
        )

        assert transcription_id == "batch789"


class TestHelpers:
    def test_unknown_turn_is_not_attributed_to_the_previous_speaker(self, service: SpeechTranscription):
        text = service._format_fast_transcription({"phrases": [
            {"speaker": 1, "text": "Hello.", "offsetMilliseconds": 0, "durationMilliseconds": 300},
            {"text": "Unattributed reply.", "offsetMilliseconds": 400, "durationMilliseconds": 400},
            {"speaker": 1, "text": "Thanks.", "offsetMilliseconds": 900, "durationMilliseconds": 300},
        ]})
        assert "--- Speaker Unknown @ 00:00:00.400 ---\n  [00:00:00.400] Unattributed reply." in text
        assert text.count("--- Speaker 1 @") == 2

    def test_processing_saves_complete_provider_result_beside_readable_transcript(self, service: SpeechTranscription):
        from test_file_text_preparation import fixture

        job, processor, command = fixture()
        provider_result = {"phrases": [{
            "speaker": 1, "text": "Hello there.", "offsetMilliseconds": 1000,
            "durationMilliseconds": 1500,
            "words": [
                {"text": "Hello", "offsetMilliseconds": 1000, "durationMilliseconds": 500},
                {"text": "there.", "offsetMilliseconds": 1700, "durationMilliseconds": 800},
            ],
        }], "durationMilliseconds": 3000}
        service.submit_transcription_job = Mock(return_value={"fast_api": True, "result": provider_result})
        processor.speech = service
        assert processor.prepare_file_text(command) == "processed"
        raw, readable = processor.storage.upload_text.call_args_list
        assert json.loads(raw.kwargs["text_content"]) == provider_result
        assert raw.kwargs["blob_name"].endswith("_transcription.json")
        assert "[00:00:01.000] Hello there. [End: 00:00:02.500]" in readable.kwargs["text_content"]
        assert job["documents"][0]["text_path"].endswith(readable.kwargs["blob_name"])

    def test_empty_result_does_not_save_a_provider_artifact(self, service: SpeechTranscription):
        save = Mock()
        with pytest.raises(TranscriptionServiceError, match="without any recognized text"):
            service.get_results({"fast_api": True, "result": {"phrases": []}}, save_provider_result=save)
        save.assert_not_called()

    def test_audio_download_failure(self, service: SpeechTranscription):
        service._parse_blob_url = Mock(side_effect=RuntimeError("boom"))

        with pytest.raises(TranscriptionServiceError, match="Failed to download audio"):
            service._download_audio_from_blob(
                "https://test.blob.core.windows.net/recordings/audio.wav"
            )

    def test_timestamp_conversion_ticks(self, service: SpeechTranscription):
        assert service._ticks_to_timestamp(50_000_000) == "00:00:05.000"

    def test_batch_timestamp_treats_large_numeric_offset_as_ticks(
        self,
        service: SpeechTranscription,
    ):
        formatted = service._format_batch_transcription(
            {
                "recognizedPhrases": [
                    {
                        "speaker": "Speaker 1",
                        "offset": 3_000_000_000,
                        "nBest": [{"display": "Hello world", "confidence": 0.95}],
                    }
                ]
            }
        )

        assert "[00:00:03.000] Hello world" in formatted
