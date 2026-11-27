import { beforeEach, describe, expect, it, vi } from "vitest";
import { getUserAnalytics } from "@/features/analytics/data/api";
import { httpClient } from "@/shared/api/client/httpClient";

vi.mock("@/shared/api/client/httpClient", () => ({
  httpClient: { get: vi.fn() },
}));

const emptyAnalytics = {
  transcription_stats: {
    total_minutes: 0,
    total_jobs: 0,
    average_job_duration: 0,
  },
  activity_stats: { jobs_created: 0, last_activity: null },
  usage_patterns: {
    most_active_hours: [],
    most_used_transcription_method: null,
    file_upload_count: 0,
    text_input_count: 0,
  },
};

describe("getUserAnalytics", () => {
  beforeEach(() => vi.clearAllMocks());

  it.each([
    undefined,
    null,
    {},
    { analytics: null },
    { analytics: {} },
    {
      analytics: {
        transcription_stats: null,
        activity_stats: null,
        usage_patterns: null,
      },
    },
  ])("defaults missing analytics sections for %j", async (data) => {
    vi.mocked(httpClient.get).mockResolvedValueOnce({ data });

    const result = await getUserAnalytics("user-123", 7);

    expect(result).toEqual({
      user_id: "user-123",
      period_days: 7,
      start_date: "",
      end_date: "",
      analytics: emptyAnalytics,
    });
    expect(httpClient.get).toHaveBeenCalledWith(
      expect.stringContaining("/user-123/analytics"),
      { params: { days: 7 } },
    );
  });

  it("preserves the backend's transcription-only response", async () => {
    const transcription_stats = {
      total_minutes: 90,
      total_jobs: 3,
      average_job_duration: 30,
    };
    vi.mocked(httpClient.get).mockResolvedValueOnce({
      data: {
        user_id: "user-123",
        period_days: 30,
        start_date: "2026-10-01",
        end_date: "2026-10-27",
        analytics: { transcription_stats },
      },
    });

    expect(await getUserAnalytics("user-123")).toEqual({
      user_id: "user-123",
      period_days: 30,
      start_date: "2026-10-01",
      end_date: "2026-10-27",
      analytics: { ...emptyAnalytics, transcription_stats },
    });
  });

  it("preserves populated sections when transcription statistics are absent", async () => {
    const activity_stats = { jobs_created: 5, last_activity: "2026-10-27" };
    const usage_patterns = {
      most_active_hours: [9, 10],
      most_used_transcription_method: "AZURE_AI_SPEECH",
      file_upload_count: 4,
      text_input_count: 1,
    };
    vi.mocked(httpClient.get).mockResolvedValueOnce({
      data: { analytics: { activity_stats, usage_patterns } },
    });

    expect((await getUserAnalytics("user-123")).analytics).toEqual({
      ...emptyAnalytics,
      activity_stats,
      usage_patterns,
    });
  });
});
