"""Timing contracts shared by standard Speech, MAI and batch transcription."""

import pytest

from transcripts.formatting import TimedText, group_timed_text, timed_phrase_parts


def word(text, start, end, speaker=1):
    return {"text": text, "offsetMilliseconds": start, "durationMilliseconds": end - start, "speaker": speaker}


def phrase(text, words, speaker=1):
    return {"text": text, "words": words, "speaker": speaker}


def grouped(phrases):
    parts = []
    for item in phrases:
        parts.extend(timed_phrase_parts(item, item["text"], item["words"]))
    return group_timed_text(parts)


def test_provider_phrase_boundaries_do_not_change_word_grouping():
    words = [word("Hello", 0, 300), word("there", 400, 800), word("Next", 900, 1100), word("sentence", 1200, 1600)]
    standard = [phrase("Hello there. Next sentence!", words)]
    mai = [phrase("Hello", words[:1]), phrase("there.", words[1:2]), phrase("Next sentence!", words[2:])]

    assert grouped(standard) == grouped(mai) == [
        TimedText("Hello there.", 1, 0, 800),
        TimedText("Next sentence!", 1, 900, 1600),
    ]


def test_overlapping_interjection_remains_a_separate_turn():
    presenter = phrase("The building is safe.", [
        word("The", 0, 200), word("building", 250, 600),
        word("is", 650, 800), word("safe", 850, 1200),
    ])
    reply = phrase("Yes.", [word("Yes", 500, 750, speaker=2)], speaker=2)
    result = grouped([presenter, reply])

    assert [(part.text, part.speaker) for part in result] == [
        ("The building", 1), ("Yes.", 2), ("is safe.", 1),
    ]
    assert result[0].end_ms > result[1].start_ms
    assert result[1].end_ms > result[2].start_ms


def test_pauses_and_long_speech_have_bounded_groups():
    parts = [TimedText("word", 1, i * 300, i * 300 + 200) for i in range(65)]
    result = group_timed_text(parts)
    assert [len(part.text.split()) for part in result] == [30, 30, 5]
    assert sum(len(part.text.split()) for part in result) == 65
    assert len(group_timed_text([TimedText("First", 1, 0, 200), TimedText("second", 1, 1500, 1700)])) == 2


def test_continuous_slow_speech_splits_before_fifteen_seconds():
    parts = [TimedText("word", 1, index * 1000, index * 1000 + 900) for index in range(20)]
    groups = group_timed_text(parts)
    assert [len(part.text.split()) for part in groups] == [15, 5]
    assert all(part.end_ms - part.start_ms <= 15_000 for part in groups)


@pytest.mark.parametrize("words", [
    [word("twenty", 1000, 1200), word("one", 1300, 1500)],
    [word("21", 1000, 1500), {"text": "people"}],
    [word("wrong", 1000, 1500), word("people", 1600, 1900)],
])
def test_incomplete_or_lexical_word_data_never_removes_displayed_text(words):
    item = {"speaker": 1, "offsetMilliseconds": 1000, "durationMilliseconds": 1000}
    assert timed_phrase_parts(item, "21 people.", words) == [TimedText("21 people.", 1, 1000, 2000)]


def test_batch_display_words_and_tick_timings_use_the_same_grouping():
    item = {"speaker": 1, "offset": "PT1S", "duration": "PT1.5S"}
    parts = timed_phrase_parts(item, "Hello there.", [
        {"word": "Hello", "offsetInTicks": 10_000_000, "durationInTicks": 5_000_000},
        {"word": "there.", "offset": "PT1.7S", "duration": "PT0.8S"},
    ])
    assert group_timed_text(parts) == [TimedText("Hello there.", 1, 1000, 2500)]


def test_unknown_times_do_not_get_fabricated_or_join_neighbouring_speech():
    parts = [TimedText("Known", 1, 0, 300), TimedText("Unknown", 1), TimedText("Later", 1, 500, 900)]
    assert group_timed_text(parts) == parts
