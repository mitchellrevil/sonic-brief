"""Validation for the vocabulary explicitly supplied to Speech."""

import re


def normalize_transcription_phrases(values: list[str]) -> list[str]:
    phrases = []
    seen = set()
    for value in values:
        phrase = value.strip()
        if not phrase or phrase.casefold() in seen:
            continue
        if len(phrase) > 100:
            raise ValueError("Each transcription hint must be 100 characters or fewer")
        seen.add(phrase.casefold())
        phrases.append(phrase)
    if len(phrases) > 100:
        raise ValueError("Use at most 100 transcription hints per list")
    return phrases


def session_transcription_phrases(template: dict, session_data) -> list[str]:
    if not isinstance(session_data, dict):
        return []
    phrases = []
    for section in template.get("pre_session_talking_points") or []:
        if not isinstance(section, dict):
            continue
        for field in section.get("fields", []):
            if not isinstance(field, dict):
                continue
            if field.get("transcription_hint") is not True or field.get("type") not in {"text", "textarea"}:
                continue
            value = session_data.get(field.get("name"))
            if isinstance(value, str):
                phrases.extend(re.split(r"[,\n]", value))
    return normalize_transcription_phrases(phrases)
