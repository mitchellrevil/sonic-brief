import logging
import json
import os
import sys
from unittest.mock import Mock

pkg_root = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
if pkg_root not in sys.path:
    sys.path.insert(0, pkg_root)

from transcripts.speakers import enrich_transcript
from transcripts.speakers import SpeakerIdentification


TRANSCRIPT = (
    "--- Speaker 1 @ 00:00:00.120 ---\n"
    "  [00:00:00.120] I am Jane and I will chair this meeting.\n"
    "--- Speaker 2 @ 00:00:05.000 ---\n"
    "  [00:00:05.000] I am the allocated social worker.\n"
)


def _analysis_service_with_response(response_text: str):
    response = Mock()
    response.output_text = response_text
    provider = Mock()
    provider.client.responses.create.return_value = response
    analysis_service = Mock()
    analysis_service._get_provider.return_value = provider
    return analysis_service


def test_identify_rewrites_high_confidence_name(caplog):
    caplog.set_level(logging.INFO)
    analysis_service = _analysis_service_with_response(
        '{"speakers":[{"speaker_id":"1","name":"Jane Smith","role":"Chair","confidence":0.93,"evidence":"introduced herself"}]}'
    )

    updated, metadata = SpeakerIdentification(
        analysis_service=analysis_service,
    ).identify(TRANSCRIPT, session_data={"chair": "Jane Smith"})

    assert "--- Speaker 1: Jane Smith @ 00:00:00.120 ---" in updated
    assert metadata["applied"] is True
    create_kwargs = analysis_service._get_provider.return_value.client.responses.create.call_args.kwargs
    assert create_kwargs["reasoning"] == {"effort": "low"}
    assert create_kwargs["max_output_tokens"] == 16000
    assert create_kwargs["text"]["format"]["type"] == "json_schema"
    assert create_kwargs["text"]["format"]["name"] == "speaker_identification"
    assert create_kwargs["text"]["format"]["strict"] is True
    payload = json.loads(create_kwargs["input"][1]["content"])
    system_prompt = create_kwargs["input"][0]["content"]
    assert "Name of Manager" in system_prompt
    assert "Name of Staff" in system_prompt
    assert payload["pre_session_form_inputs"] == {"chair": "Jane Smith"}
    assert "session_data" not in payload
    assert "speaker_identification.prompt_submitted" in caplog.text
    assert "model=gpt-5.6-luna" in caplog.text
    assert "speaker_ids=[\"1\", \"2\"]" in caplog.text
    assert "speaker_identification.response_received" in caplog.text


def test_identify_falls_back_to_role_when_name_is_uncertain():
    analysis_service = _analysis_service_with_response(
        '{"speakers":[{"speaker_id":"2","name":"Sam Lee","role":"Social worker","confidence":0.42,"evidence":"allocated social worker"}]}'
    )

    updated, _metadata = SpeakerIdentification(
        analysis_service=analysis_service,
    ).identify(TRANSCRIPT, session_data={"attendees": ["Sam Lee"]})

    assert "--- Speaker 1: Participant 1 @ 00:00:00.120 ---" in updated
    assert "--- Speaker 2: Social worker @ 00:00:05.000 ---" in updated
    assert "Sam Lee" not in updated


def test_identify_uses_participant_fallback_when_model_output_is_malformed():
    analysis_service = _analysis_service_with_response("not json")

    updated, metadata = SpeakerIdentification(
        analysis_service=analysis_service,
    ).identify(TRANSCRIPT)

    assert "--- Speaker 1: Participant 1 @ 00:00:00.120 ---" in updated
    assert "--- Speaker 2: Participant 2 @ 00:00:05.000 ---" in updated
    assert metadata["applied"] is True


def test_speaker_model_is_skipped_when_the_template_disables_identification():
    model = Mock()
    result = enrich_transcript(TRANSCRIPT, prompt_metadata={}, session_data={},
                               analysis_service=model, model="test", job_id="job", correlation_id="run")
    assert result.text == TRANSCRIPT
    assert result.speaker_identification is None
    model._get_provider.assert_not_called()


def test_existing_names_are_preserved_without_calling_the_model():
    transcript = TRANSCRIPT.replace("Speaker 1 @", "Speaker 1: Jane Smith @").replace("Speaker 2 @", "Speaker 2: Sam Lee @")
    analysis_service = Mock()
    updated, metadata = SpeakerIdentification(analysis_service=analysis_service).identify(transcript)
    assert updated == transcript
    assert metadata == {"applied": False, "reason": "labels_already_provided"}
    analysis_service._get_provider.assert_not_called()


def test_only_unlabeled_speakers_are_enriched_even_when_the_model_returns_other_names():
    transcript = TRANSCRIPT.replace("Speaker 1 @", "Speaker 1: Jane Smith @")
    analysis_service = _analysis_service_with_response('{"speakers":[{"speaker_id":"1","name":"Wrong name","confidence":1},{"speaker_id":"2","name":"Sam Lee","confidence":1}]}')
    updated, _ = SpeakerIdentification(analysis_service=analysis_service).identify(transcript)
    assert "Speaker 1: Jane Smith @" in updated
    assert "Speaker 2: Sam Lee @" in updated
    payload = json.loads(analysis_service._get_provider.return_value.client.responses.create.call_args.kwargs["input"][1]["content"])
    assert payload["speaker_ids"] == ["2"]


def test_unattributed_captions_persist_an_explanation_without_inventing_speakers():
    analysis_service = Mock()
    from core.contracts import SourceOutcome
    from test_file_text_preparation import fixture

    job, processor, _, request = fixture("vtt")
    processor.get_analysis_model = lambda: analysis_service
    processor.config.speaker_identification_model = "test"
    job["prompt_subcategory_id"] = "captions"
    processor.job_store.get_prompt_metadata.return_value = {"speaker_identification_enabled": True}
    processor.document_extractor.process_file.return_value = "Hello everyone.\nWelcome to the review."
    assert processor.extract_step(request).status == SourceOutcome.READY
    assert job["documents"][0]["speaker_identification"] == {"applied": False, "reason": "no_speaker_headers"}
    analysis_service._get_provider.assert_not_called()
