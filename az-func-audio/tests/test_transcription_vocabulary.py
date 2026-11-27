
import pytest

from transcripts.vocabulary import transcription_phrases


FORM = [{"fields": [
    {"name": "attendees", "type": "text", "transcription_hint": True},
    {"name": "notes", "type": "textarea"},
]}]


def test_combines_only_explicit_sources_without_duplicates():
    assert transcription_phrases(
        {"transcription_phrases": [" EHCP ", "Athersley", ""], "preSessionTalkingPoints": FORM},
        {"attendees": "ehcp, Jane Smith\n Athersley , SENCO", "notes": "Never use this"},
    ) == ["EHCP", "Athersley", "Jane Smith", "SENCO"]


def test_missing_legacy_vocabulary_is_empty():
    assert transcription_phrases({}, {"attendees": "Not opted in"}) == []


def test_oversized_persisted_hint_is_rejected():
    with pytest.raises(ValueError):
        transcription_phrases({"preSessionTalkingPoints": FORM}, {"attendees": "x" * 101})


def test_processing_passes_template_and_saved_session_hints_to_transcription():
    from test_file_text_preparation import fixture

    job, processor, command = fixture()
    job.update(prompt_subcategory_id="template", pre_session_form_data={"attendees": "Jane Smith,ehcp"})
    job["documents"][0]["audio_duration_minutes"] = 5
    processor.cosmos.get_prompt_metadata.return_value = {"transcription_phrases": ["EHCP"], "preSessionTalkingPoints": FORM}
    processor.speech.submit_transcription_job.return_value = "batch-id"
    assert processor.prepare_file_text(command) == "waiting"
    processor.speech.submit_transcription_job.assert_called_once_with(
        job["documents"][0]["file_path"], file_size_bytes=None, audio_duration_minutes=5,
        phrase_hints=["EHCP", "Jane Smith"],
    )


def test_legacy_and_unmarked_answers_never_supply_hints():
    assert transcription_phrases({"preSessionTalkingPoints": ["Legacy guidance"]}, {"attendees": "Jane"}) == []
    assert transcription_phrases({"pre_session_talking_points": FORM}, {"attendees": 123, "notes": "Private", "__sonic_transcription_hints": "Old"}) == []
    assert transcription_phrases({"pre_session_talking_points": FORM}, {"attendees": "Jane"}) == ["Jane"]
