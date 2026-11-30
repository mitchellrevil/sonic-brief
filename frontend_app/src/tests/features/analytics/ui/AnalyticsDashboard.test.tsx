import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AnalyticsDashboard } from "@/features/analytics/ui/AnalyticsDashboard";
import { PermissionLevel, hasPermissionLevel } from "@/types/permissions";

const mockUseAnalyticsData = vi.fn();

vi.mock("@/features/analytics/ui/hooks/useAnalyticsData", () => ({
  useAnalyticsData: () => mockUseAnalyticsData(),
}));

vi.mock("@/hooks/useBreadcrumbs", () => ({
  useBreadcrumbs: () => [],
}));

vi.mock("@/features/analytics/data/api", () => ({
  exportPromptAnalyticsCSV: vi.fn(),
  exportSystemAnalyticsCSV: vi.fn(),
}));

vi.mock("@/features/analytics/ui/AddUserToBusinessUnitDialog", () => ({
  AddUserToBusinessUnitDialog: () => <div>Add User Dialog</div>,
}));

vi.mock("@/features/analytics/ui/AnalyticsChart", () => ({
  AnalyticsChart: () => <div>Analytics Chart</div>,
}));

vi.mock("@/features/analytics/ui/RecentJobsCard", () => ({
  RecentJobsCard: () => <div>Recent Jobs Card</div>,
}));

vi.mock("@/features/analytics/ui/ActivityDashboard", () => ({
  ActivityDashboard: () => <div>Activity Dashboard</div>,
}));

vi.mock("@/features/analytics/ui/UserAdoptionBoard", () => ({
  UserAdoptionBoard: () => <div>User Adoption Board</div>,
}));

vi.mock("@/features/analytics/ui/PromptLeaderboard", () => ({
  PromptLeaderboard: () => <div>Prompt Leaderboard</div>,
}));

vi.mock("@/features/analytics/ui/analytics-insights", () => ({
  buildAnalyticsInsights: () => ({
    coverage: { trackedUsers: 12 },
  }),
}));

describe("AnalyticsDashboard", () => {
  beforeEach(() => {
    mockUseAnalyticsData.mockReset();
    mockUseAnalyticsData.mockReturnValue({
      analyticsPeriod: 30,
      setAnalyticsPeriod: vi.fn(),
      selectedBusinessUnit: null,
      setSelectedBusinessUnit: vi.fn(),
      businessUnits: [],
      systemAnalytics: {
        start_date: "2026-03-01",
        end_date: "2026-03-15",
        analytics: {
          total_jobs: 42,
          total_minutes: 90,
          recent_jobs: [],
          trends: {
            daily_activity: { "2026-03-14": 10 },
          },
        },
      },
      analyticsLoading: false,
      isAdmin: false,
      isEditor: true,
      editorBusinessUnitIds: ["bu-1"],
      effectiveBusinessUnitId: null,
      analyticsData: [],
    });
  });

  it("hides Activity and Adoption from editors while retaining other analytics", async () => {
    const user = userEvent.setup();
    render(<AnalyticsDashboard />);

    expect(screen.queryByRole("tab", { name: /overview/i })).toBeNull();
    expect(screen.queryByRole("tab", { name: /activity/i })).toBeNull();
    expect(screen.queryByText("User Adoption Board")).toBeNull();
    expect(screen.queryByText("Activity Dashboard")).toBeNull();
    expect(screen.getByRole("tab", { name: /^jobs$/i })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByText("Analytics Chart")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /templates/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^recent$/i })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /templates/i }));
    expect(screen.getByText("Prompt Leaderboard")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /^recent$/i }));
    expect(screen.getByText("Recent Jobs Card")).toBeInTheDocument();
  });

  it.each([PermissionLevel.ADMIN, PermissionLevel.MODERATOR])(
    "retains Adoption and Activity for %s and hides them if the role changes",
    async (permission) => {
      const user = userEvent.setup();
      const editorData = mockUseAnalyticsData();
      mockUseAnalyticsData.mockReturnValue({
        ...editorData,
        isAdmin: hasPermissionLevel(permission, PermissionLevel.ADMIN),
      });
      const { rerender } = render(<AnalyticsDashboard />);

      expect(screen.getByRole("tab", { name: /overview/i })).toHaveAttribute(
        "aria-selected",
        "true",
      );
      expect(screen.getByText("User Adoption Board")).toBeInTheDocument();

      await user.click(screen.getByRole("tab", { name: /activity/i }));
      expect(screen.getByText("Activity Dashboard")).toBeInTheDocument();

      mockUseAnalyticsData.mockReturnValue(editorData);
      rerender(<AnalyticsDashboard />);
      expect(
        screen.queryByRole("tab", { name: /activity|overview/i }),
      ).toBeNull();
      expect(screen.queryByText("Activity Dashboard")).toBeNull();
      expect(screen.queryByText("User Adoption Board")).toBeNull();
      expect(screen.getByRole("tab", { name: /^jobs$/i })).toHaveAttribute(
        "aria-selected",
        "true",
      );
    },
  );

  it("hides restricted reporting while permissions are unavailable", () => {
    mockUseAnalyticsData.mockReturnValue({
      ...mockUseAnalyticsData(),
      isAdmin: false,
      isEditor: false,
    });
    render(<AnalyticsDashboard />);
    expect(
      screen.queryByRole("tab", { name: /activity|overview/i }),
    ).toBeNull();
    expect(screen.queryByText("User Adoption Board")).toBeNull();
    expect(screen.getByText("Analytics Chart")).toBeInTheDocument();
  });
});
