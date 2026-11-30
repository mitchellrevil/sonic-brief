import { describe, expect, test } from "vitest";
import { parseTranscription } from "@/lib/transcription-parser";

describe("parseTranscription", () => {
  test("retains timed segment ends and overlapping turns without showing timing metadata as speech", () => {
    const parsed = parseTranscription(
      [
        "--- Speaker 1 @ 00:00:01.000 ---",
        "  [00:00:01.000] The building [End: 00:00:02.500] [Confidence: 0.72]",
        "--- Speaker 2 @ 00:00:02.000 ---",
        "  [00:00:02.000] Yes. [End: 00:00:02.700]",
        "--- Speaker 1 @ 00:00:02.600 ---",
        "  [00:00:02.600] is safe. [End: 00:00:04.000]",
      ].join("\n"),
    );
    expect(
      parsed.segments.map(({ text, speakerId, startTime, endTime }) => [
        text,
        speakerId,
        startTime,
        endTime,
      ]),
    ).toEqual([
      ["The building", "1", 1, 2.5],
      ["Yes.", "2", 2, 2.7],
      ["is safe.", "1", 2.6, 4],
    ]);
    expect(parsed.segments[0].confidence).toBe(0.72);
    expect(parsed.totalDuration).toBe(4);
  });

  test("retains timing on transcripts without speaker headers", () => {
    const parsed = parseTranscription(
      "[00:00:01.000] Hello there. [End: 00:00:03.000]",
    );
    expect(parsed.segments[0]).toMatchObject({
      text: "Hello there.",
      startTime: 1,
      endTime: 3,
    });
    expect(parsed.totalDuration).toBe(3);
  });

  test("continues to parse old transcripts without end times", () => {
    const parsed = parseTranscription(
      "--- Speaker 1 @ 00:00:01.000 ---\n  [00:00:01.000] Hello there.",
    );
    expect(parsed.segments[0]).toMatchObject({
      text: "Hello there.",
      startTime: 1,
      endTime: 1,
    });
    expect(parsed.totalDuration).toBe(1);
  });

  test("retains speaker names from WebVTT voice annotations with classes", () => {
    const parsed = parseTranscription(
      "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v.meeting.speaker Alex>Hello</v>",
    );
    expect(parsed.segments[0]).toMatchObject({
      speakerLabel: "Alex",
      text: "Hello",
      startTime: 1,
    });
  });
  test("renders original Teams WebVTT cues with speakers and timestamps", () => {
    const parsed = parseTranscription(
      [
        "WEBVTT",
        "Kind: captions",
        "",
        "opaque-cue-id",
        "00:00:01.000 --> 00:00:02.500",
        "<v Alex &amp; Sam>Hello &amp; welcome</v>",
        "",
        "00:00:03.000 --> 00:00:04.000",
        "<v Jordan>Good morning</v>",
      ].join("\n"),
    );

    expect(parsed.isValid).toBe(true);
    expect(
      parsed.segments.map((segment) => [
        segment.speakerLabel,
        segment.text,
        segment.startTime,
      ]),
    ).toEqual([
      ["Alex & Sam", "Hello & welcome", 1],
      ["Jordan", "Good morning", 3],
    ]);
    expect(parsed.totalDuration).toBe(4);
  });

  test("does not invent a speaker for unattributed Teams captions", () => {
    const parsed = parseTranscription(
      [
        "WEBVTT",
        "",
        "00:00:01.000 --> 00:00:02.500",
        "Good morning",
        "",
        "00:00:03.000 --> 00:00:04.000",
        "Hello",
      ].join("\n"),
    );

    expect(parsed.isValid).toBe(true);
    expect(parsed.speakers).toEqual([]);
    expect(
      parsed.segments.map((segment) => [segment.speakerLabel, segment.text]),
    ).toEqual([
      ["", "Good morning"],
      ["", "Hello"],
    ]);
  });

  test("shows speaker names from processed Teams VTT text", () => {
    const parsed = parseTranscription(
      [
        "--- Alex (RESEARCH & SUPPORT) ---",
        "  First line",
        "  continues here.",
        "--- Jordan ---",
        "  Reply.",
        "--- Alex (RESEARCH & SUPPORT) ---",
        "  Follow-up.",
      ].join("\n"),
    );

    expect(parsed.speakers.map((speaker) => speaker.label)).toEqual([
      "Alex (RESEARCH & SUPPORT)",
      "Jordan",
    ]);
    expect(parsed.segments.map((segment) => segment.speakerLabel)).toEqual([
      "Alex (RESEARCH & SUPPORT)",
      "Alex (RESEARCH & SUPPORT)",
      "Jordan",
      "Alex (RESEARCH & SUPPORT)",
    ]);
    expect(parsed.segments.map((segment) => segment.text)).toEqual([
      "First line",
      "continues here.",
      "Reply.",
      "Follow-up.",
    ]);
  });

  test("parses named speaker headers without changing speaker ids", () => {
    const parsed = parseTranscription(
      [
        "--- Speaker 1: Jane Smith @ 00:00:00.120 ---",
        "  [00:00:00.120] Hello",
        "--- Speaker 2 @ 00:00:05.000 ---",
        "  [00:00:05.000] Hi",
      ].join("\n"),
    );

    expect(parsed.speakers.map((speaker) => speaker.id)).toEqual(["1", "2"]);
    expect(parsed.speakers.map((speaker) => speaker.label)).toEqual([
      "Jane Smith",
      "Speaker 2",
    ]);
    expect(parsed.segments[0].speakerLabel).toBe("Jane Smith");
    expect(parsed.isValid).toBe(true);
  });
});
