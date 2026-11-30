import { afterEach, describe, expect, it, vi } from "vitest";
import type { Adoption } from "@/features/analytics/data/activity";
import {
  activityTrend,
  londonDate,
} from "@/features/analytics/ui/activity-presentation";

describe("Activity reporting dates and gaps", () => {
  afterEach(() => vi.useRealTimers());
  it("keeps unobserved dates as gaps, including before collection started", () => {
    const report = {
      start_date: "2026-10-24",
      end_date: "2026-10-26",
      trends: [{ day: "2026-10-25", total_uses: 8, successful_users: 2 }],
    } as Adoption;
    expect(activityTrend(report)).toEqual([
      { day: "2026-10-24", uses: null, users: null },
      { day: "2026-10-25", uses: 8, users: 2 },
      { day: "2026-10-26", uses: null, users: null },
    ]);
  });
  it("uses London calendar dates across UTC midnight and the autumn clock change", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-10-24T23:30:00Z"));
    expect(londonDate()).toBe("2026-10-25");
    expect(londonDate(1)).toBe("2026-10-24");
    vi.setSystemTime(new Date("2026-10-25T23:30:00Z"));
    expect(londonDate()).toBe("2026-10-25");
  });
});
