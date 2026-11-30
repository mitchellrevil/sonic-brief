"""Build Speech hints from the two explicit vocabulary sources."""

import re


def transcription_phrases(template: dict, session_data: dict) -> list[str]:
    values = template.get("transcription_phrases") or []
    if not isinstance(values, list):
        values = []
    session_values = []
    sections = template.get("preSessionTalkingPoints") or template.get("pre_session_talking_points") or []
    for section in sections:
        if not isinstance(section, dict):
            continue
        for field in section.get("fields", []):
            if not isinstance(field, dict):
                continue
            if field.get("transcription_hint") is not True or field.get("type") not in {"text", "textarea"}:
                continue
            value = session_data.get(field.get("name"))
            if isinstance(value, str):
                session_values.extend(re.split(r"[,\n]", value))
    return _normalize([*_normalize(values, 100), *_normalize(session_values, 100)], 200)


def _normalize(values: list, limit: int) -> list[str]:
    phrases = []
    seen = set()
    for value in values:
        if not isinstance(value, str):
            continue
        phrase = value.strip()
        if not phrase or phrase.casefold() in seen:
            continue
        if len(phrase) > 100 or len(phrases) >= limit:
            raise ValueError("Transcription vocabulary exceeds the supported size")
        phrases.append(phrase)
        seen.add(phrase.casefold())
    return phrases
