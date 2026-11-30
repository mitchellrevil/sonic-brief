import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { UserMinutesResponse } from "@/types/api";
import { UserOverview } from "@/features/analytics/ui/UserOverview";
import { httpClient } from "@/shared/api/client/httpClient";
import { PermissionLevel } from "@/types/permissions";

vi.mock("@/shared/api/client/httpClient", () => ({
  httpClient: { get: vi.fn() },
}));
vi.mock("@/features/analytics/ui/ActivityDashboard", () => ({
  ActivityDashboard: () => <div>Feature activity dashboard</div>,
}));

const user = {
  id: "user-123",
  name: "Test user",
  email: "test@example.com",
  permission: PermissionLevel.USER,
};
const clients: Array<QueryClient> = [];

afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.length = 0;
  vi.resetAllMocks();
});

function renderOverview(analytics?: unknown) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  if (analytics !== undefined) {
    client.setQueryData(["user-analytics", user.id, "30"], analytics);
  }
  render(
    <QueryClientProvider client={client}>
      <UserOverview userId={user.id} />
    </QueryClientProvider>,
  );
}

describe("admin user overview", () => {
  it.each([
    {},
    { analytics: {} },
    { analytics: { transcription_stats: null } },
  ])(
    "keeps rendering cached partial analytics while minutes load: %j",
    async (analytics) => {
      let resolveMinutes!: (value: {
        data: Partial<UserMinutesResponse>;
      }) => void;
      vi.mocked(httpClient.get).mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveMinutes = resolve;
          }),
      );
      renderOverview(analytics);

      expect(
        screen.getByText("Feature activity dashboard"),
      ).toBeInTheDocument();
      await userEvent.click(screen.getByRole("tab", { name: "Transcription" }));
      expect(screen.getByText("Total Transcription Time")).toBeInTheDocument();

      act(() =>
        resolveMinutes({ data: { total_minutes: 90, total_records: 3 } }),
      );
      expect(await screen.findByText("1h 30m")).toBeInTheDocument();
      expect(screen.getByText("3")).toBeInTheDocument();
      expect(screen.getByText("30m")).toBeInTheDocument();
    },
  );

  it("uses normalised defaults when analytics are partial and minutes fail", async () => {
    vi.mocked(httpClient.get).mockImplementation((url) => {
      if (String(url).endsWith("/minutes"))
        return Promise.reject(new Error("Minutes unavailable"));
      return Promise.resolve({ data: { analytics: {} } });
    });
    renderOverview();
    await userEvent.click(screen.getByRole("tab", { name: "Transcription" }));

    expect(await screen.findAllByText("0m")).toHaveLength(2);
    expect(screen.getByText("0")).toBeInTheDocument();
  });

  it("uses valid analytics totals when minutes fail", async () => {
    vi.mocked(httpClient.get).mockImplementation((url) => {
      if (String(url).endsWith("/minutes"))
        return Promise.reject(new Error("Minutes unavailable"));
      return Promise.resolve({
        data: {
          analytics: {
            transcription_stats: {
              total_minutes: 90,
              total_jobs: 3,
              average_job_duration: 30,
            },
          },
        },
      });
    });
    renderOverview();
    await userEvent.click(screen.getByRole("tab", { name: "Transcription" }));

    expect(await screen.findByText("1h 30m")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("30m")).toBeInTheDocument();
  });
});
