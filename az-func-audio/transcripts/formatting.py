"""Group timed Speech words without depending on provider phrase boundaries."""

from dataclasses import dataclass
import math
import re
from typing import Any, Iterable


@dataclass(frozen=True)
class TimedText:
    text: str
    speaker: Any = None
    start_ms: int | None = None
    end_ms: int | None = None
    confidence: float | None = None


def speech_time_ms(payload: dict, field: str) -> int | None:
    """Read documented Speech millisecond, tick or ISO duration fields."""
    for key, divisor in ((f"{field}Milliseconds", 1), (f"{field}InTicks", 10_000)):
        value = payload.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if math.isfinite(value) and value >= 0:
                return round(value / divisor)
    value = payload.get(field)
    if isinstance(value, str):
        match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(\d+(?:\.\d+)?)S", value)
        if match:
            hours, minutes, seconds = match.groups()
            return round((int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds)) * 1000)
    return None


def timed_phrase_parts(phrase: dict, text: str, words: Any) -> list[TimedText]:
    """Use word timings only when they cover the complete displayed text."""
    start = speech_time_ms(phrase, "offset")
    duration = speech_time_ms(phrase, "duration")
    confidence = phrase.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        confidence = None
    fallback = TimedText(
        text, phrase.get("speaker"), start,
        start + duration if start is not None and duration is not None else None,
        confidence,
    )
    if not isinstance(words, list) or not words:
        return [fallback]

    # Keep display punctuation/capitalisation. Lexical words can differ from the
    # displayed text (for example "twenty one" versus "21"); never drop text to fit.
    tokens = list(re.finditer(r"\S+", text))
    if len(tokens) != len(words):
        return [fallback]
    parts = []
    for token, word in zip(tokens, words):
        if not isinstance(word, dict):
            return [fallback]
        word_text = word.get("text") or word.get("word")
        if not isinstance(word_text, str):
            return [fallback]
        if re.sub(r"\W", "", token.group()).casefold() != re.sub(r"\W", "", word_text).casefold():
            return [fallback]
        word_start = speech_time_ms(word, "offset")
        word_duration = speech_time_ms(word, "duration")
        if word_start is None or word_duration is None:
            return [fallback]
        word_confidence = word.get("confidence", confidence)
        if not isinstance(word_confidence, (int, float)) or isinstance(word_confidence, bool):
            word_confidence = None
        parts.append(TimedText(
            token.group(), word.get("speaker", phrase.get("speaker")),
            word_start, word_start + word_duration, word_confidence,
        ))
    return parts


def group_timed_text(parts: Iterable[TimedText]) -> list[TimedText]:
    """Split at speakers, sentences, one-second pauses, 30 words or 15 seconds."""
    ordered = list(parts)
    # Interleave overlapping phrases so an interruption cannot be swallowed by
    # a long phrase. Preserve the provider order if any start time is unknown.
    if all(part.start_ms is not None for part in ordered):
        ordered.sort(key=lambda part: part.start_ms)
    groups = []
    pending: list[TimedText] = []

    def flush() -> None:
        if not pending:
            return
        confidences = [part.confidence for part in pending if part.confidence is not None]
        groups.append(TimedText(
            " ".join(part.text for part in pending), pending[0].speaker,
            pending[0].start_ms, pending[-1].end_ms,
            min(confidences) if confidences else None,
        ))
        pending.clear()

    for part in ordered:
        if pending:
            previous = pending[-1]
            untimed = any(value is None for value in (
                previous.end_ms, part.start_ms, part.end_ms, pending[0].start_ms,
            ))
            split = str(previous.speaker) != str(part.speaker) or untimed
            if not untimed:
                split = split or part.start_ms - previous.end_ms >= 1000
                split = split or part.start_ms < previous.end_ms
                split = split or part.end_ms - pending[0].start_ms > 15_000
            split = split or sum(len(item.text.split()) for item in pending) + len(part.text.split()) > 30
            if split:
                flush()
        pending.append(part)
        if re.search(r"[.!?][\"'\u2019\u201d)]*$", part.text):
            flush()
    flush()
    return groups
