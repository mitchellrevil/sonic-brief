import pytest
from pydantic import ValidationError

from app.schemas.prompt_catalog import PromptTemplateCreate, PromptTemplatePatch
from app.utils.transcription_hints import session_transcription_phrases
from app.services.prompts.form_definition import validate_form_definition
from app.services.prompts.talking_points_service import TalkingPointsService


def test_template_vocabulary_is_normalized_and_can_be_cleared():
    created = PromptTemplateCreate(folder_id="folder-1", name="Meeting", prompts={"main": "Summarise"},
                                   transcription_phrases=[" EHCP ", "ehcp", "", "Athersley"])
    assert created.transcription_phrases == ["EHCP", "Athersley"]
    assert PromptTemplatePatch(transcription_phrases=[]).model_dump(exclude_unset=True) == {"transcription_phrases": []}
    assert PromptTemplateCreate(folder_id="folder-1", name="Meeting", prompts={"main": "Summarise"}).transcription_phrases == []


@pytest.mark.parametrize("phrases", [None, ["x" * 101], [str(i) for i in range(101)]])
def test_invalid_template_vocabulary_is_rejected(phrases):
    with pytest.raises(ValidationError):
        PromptTemplatePatch(transcription_phrases=phrases)


def test_only_marked_text_answers_supply_hints():
    form = [{"fields": [
        {"name": "names", "label": "Names", "type": "text", "transcription_hint": True},
        {"name": "terms", "label": "Terms", "type": "textarea", "transcription_hint": True},
        {"name": "notes", "label": "Notes", "type": "text"},
    ]}]
    template = {"pre_session_talking_points": form}
    assert session_transcription_phrases(template, {"names": " Jane Smith, EHCP", "terms": "ehcp\nSENCO", "notes": "x" * 500}) == ["Jane Smith", "EHCP", "SENCO"]
    assert session_transcription_phrases(template, {"names": 123}) == []
    with pytest.raises(ValueError):
        session_transcription_phrases(template, {"names": "x" * 101})
    validate_form_definition(form)
    service = TalkingPointsService()
    for conversion in [service.validate_talking_points_structure, service.convert_talking_points_to_response, service.normalize_talking_points_sections]:
        assert conversion(form)[0]["fields"][0]["transcription_hint"] is True


@pytest.mark.parametrize("kind,flag", [("date", True), ("text", "true"), ("checkbox", True)])
def test_hint_flag_requires_boolean_and_text_input(kind, flag):
    with pytest.raises(ValueError):
        validate_form_definition([{"fields": [{"name": "name", "label": "Name", "type": kind, "transcription_hint": flag}]}])
