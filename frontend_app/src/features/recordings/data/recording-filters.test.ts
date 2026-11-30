import { describe, expect, it } from "vitest";
import { matchesRecordingStatus } from "./recording-filters";

describe("queued job filtering", () => {
  it("includes legacy Uploaded jobs under Queued", () => {
    expect(matchesRecordingStatus("queued", "queued")).toBe(true);
    expect(matchesRecordingStatus("uploaded", "queued")).toBe(true);
    expect(matchesRecordingStatus("transcribing", "queued")).toBe(false);
  });
  it("preserves bookmarked Uploaded filters", () => {
    expect(matchesRecordingStatus("queued", "uploaded")).toBe(true);
  });
});
