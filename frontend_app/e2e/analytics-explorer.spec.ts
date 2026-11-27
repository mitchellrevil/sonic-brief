import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const userId = "11111111-1111-4111-8111-111111111111";
const coverage = {
  collection_started_at: "2026-09-09T12:00:00Z",
  fresh_through: "2026-10-08T13:55:00Z",
  status: "observed",
  history_note: "Retained observed history",
};
const featureRows = [
  {
    feature: "recording_normal",
    successful_users: 42,
    total_uses: 186,
    exposed_users: 60,
    repeat_users: 23,
  },
  {
    feature: "recording_hybrid",
    successful_users: 28,
    total_uses: 104,
    exposed_users: 53,
    repeat_users: 14,
  },
  {
    feature: "analysis_chat",
    successful_users: 35,
    total_uses: 124,
    exposed_users: 55,
    repeat_users: 18,
  },
  {
    feature: "analysis_edit",
    successful_users: 31,
    total_uses: 88,
    exposed_users: 48,
    repeat_users: 12,
  },
  {
    feature: "reprocessing",
    successful_users: 18,
    total_uses: 39,
    exposed_users: 42,
    repeat_users: 7,
  },
  {
    feature: "sharing_create",
    successful_users: 12,
    total_uses: 27,
    exposed_users: 38,
    repeat_users: 4,
  },
].map((row) => ({
  ...row,
  availability: "observed",
  observed_adoption: row.successful_users / row.exposed_users,
  stages: {
    attempted: row.total_uses + 5,
    succeeded: row.total_uses,
    failed: 3,
    cancelled: 2,
  },
  milestones: { "succeeded:completed": row.total_uses },
  uses_by_source: {},
  uses_by_initiator: {},
}));
const unavailable = {
  feature: "teams_import",
  availability: "unavailable",
  successful_users: null,
  total_uses: null,
  exposed_users: null,
  repeat_users: null,
  observed_adoption: null,
  stages: {},
  milestones: {},
  uses_by_source: {},
  uses_by_initiator: {},
};
async function mountExplorer(
  page: Page,
  {
    isAdmin = true,
    unknown = false,
  }: { isAdmin?: boolean; unknown?: boolean } = {},
) {
  const requests: Array<string> = [];
  const errors: Array<string> = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.clock.install({ time: new Date("2026-10-08T14:00:00Z") });
  await page.route("**/__analytics-harness", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: '<!doctype html><html><head><title>Sonic Analytics acceptance</title><link rel="stylesheet" href="/src/styles.css"></head><body><main id="root" class="mx-auto max-w-7xl p-4 sm:p-6"></main></body></html>',
    }),
  );
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    requests.push(url.pathname + url.search);
    let body: unknown = {
      items: [],
      total: 0,
      limit: 100,
      offset: 0,
      has_more: false,
    };
    if (url.pathname.endsWith("/analytics/adoption")) {
      const selectedUser = url.searchParams.get("user_id");
      const selectedFeature = url.searchParams.get("feature");
      const start = url.searchParams.get("start_date") ?? "2026-09-09";
      const end = url.searchParams.get("end_date") ?? "2026-10-08";
      const rows = [...featureRows, unavailable].filter(
        (row) => !selectedFeature || row.feature === selectedFeature,
      );
      body = {
        start_date: start,
        end_date: end,
        coverage: unknown
          ? {
              ...coverage,
              status: "unknown",
              collection_started_at: null,
              fresh_through: null,
            }
          : coverage,
        successful_users: unknown ? null : selectedUser ? 1 : 60,
        total_uses: unknown ? null : selectedUser ? 9 : 568,
        monthly_usage: unknown
          ? []
          : [
              {
                month: "2026-09",
                active_users: 42,
                newly_observed_users: 42,
                returning_users: 0,
                total_uses: 270,
                complete_month: start <= "2026-09-01",
              },
              {
                month: "2026-10",
                active_users: 45,
                newly_observed_users: 18,
                returning_users: 27,
                total_uses: 298,
                complete_month: false,
              },
            ],
        cohorts: unknown
          ? []
          : [
              {
                month: "2026-09",
                users: 42,
                returns: [1, 2, 3].map((months_later) => ({
                  months_later,
                  returned_users: null,
                  rate: null,
                })),
              },
              {
                month: "2026-10",
                users: 18,
                returns: [1, 2, 3].map((months_later) => ({
                  months_later,
                  returned_users: null,
                  rate: null,
                })),
              },
            ],
        features: unknown
          ? rows.map((row) => ({
              ...row,
              availability:
                row.feature === "teams_import" ? "unavailable" : "unknown",
              successful_users: null,
              total_uses: null,
              exposed_users: null,
              repeat_users: null,
              observed_adoption: null,
              stages: {},
              milestones: {},
            }))
          : rows,
        trends: unknown
          ? []
          : Array.from({ length: 30 }, (_, index) => ({
              day: new Date(Date.UTC(2026, 8, 9 + index))
                .toISOString()
                .slice(0, 10),
              successful_users: 8 + (index % 5) * 3,
              total_uses: 12 + (index % 7) * 6 + index,
            })).filter((point) => point.day >= start && point.day <= end),
      };
    }
    if (url.pathname.endsWith("/search"))
      body = {
        users: [
          { id: userId, name: "Alex Morgan", email: "alex@example.test" },
        ],
        total: 1,
        limit: 20,
        offset: 0,
        has_more: false,
      };
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
  await page.goto("/__analytics-harness");
  await page.evaluate(
    async ({ isAdmin: adminMode }) => {
      const load = (path: string) => import(path);
      const refresh = await load("/@react-refresh");
      refresh.default.injectIntoGlobalHook(window);
      (window as any).$RefreshReg$ = () => {};
      (window as any).$RefreshSig$ = () => (type: unknown) => type;
      (window as any).__vite_plugin_react_preamble_installed__ = true;
      const harness = await load("/e2e/harness/analytics-explorer.tsx");
      (window as any).setAnalyticsDays = harness.mountExplorer(adminMode);
    },
    { isAdmin },
  );
  await expect(page.getByLabel("Activity start date")).toBeVisible();
  await expect(
    page.getByText(unknown ? /Coverage unknown/ : /Collection active/),
  ).toBeVisible();
  return { requests, errors };
}

test("administrator reviews counts, sorts and expands features without changing scope", async ({
  page,
}, testInfo) => {
  const { requests, errors } = await mountExplorer(page);
  await expect(
    page.getByRole("heading", { name: "Feature usage", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("columnheader", { name: "Users", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("columnheader", { name: "Uses", exact: true }),
  ).toBeVisible();
  const normal = page.getByRole("row").filter({
    has: page.getByRole("button", { name: "Normal recording", exact: true }),
  });
  await expect(normal.getByRole("cell").nth(0)).toHaveText("42");
  await expect(normal.getByRole("cell").nth(1)).toHaveText("186");
  await expect(page.getByText("Observed reach", { exact: true })).toHaveCount(
    0,
  );
  await expect(page.locator(".recharts-wrapper")).toHaveCount(0);
  await expect(
    page.getByRole("tab", { name: "Long-term adoption" }),
  ).toHaveCount(0);
  await page.getByLabel("Show users on multiple days").check();
  await expect(normal.getByRole("cell").nth(2)).toHaveText("23");
  await page.getByLabel("Sort features").selectOption("uses");
  const chatGroup = page
    .locator("tbody")
    .filter({ hasText: "Chat and editing" });
  await expect(chatGroup.getByRole("button").first()).toHaveText(
    "Analysis chat",
  );
  await page.getByLabel("Sort features").selectOption("users");
  await page.getByRole("button", { name: "Reprocessing", exact: true }).click();
  await expect(
    page.getByText("Completed reprocessing", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Reprocessing", exact: true }),
  ).toHaveAttribute("aria-expanded", "true");
  await expect(
    page.getByRole("img", {
      name: "Daily users for Reprocessing",
      exact: true,
    }),
  ).toBeVisible();
  await expect
    .poll(() =>
      requests.some(
        (request) =>
          request.includes("feature=reprocessing") &&
          request.includes("business_unit_id=unit-a"),
      ),
    )
    .toBeTruthy();
  const graph = page.getByRole("region", {
    name: "Reprocessing usage over time",
  });
  await graph.getByRole("button", { name: "Uses", exact: true }).click();
  await expect(
    page.getByRole("img", { name: "Daily uses for Reprocessing", exact: true }),
  ).toBeVisible();
  await expect(
    graph.getByRole("button", { name: "Uses", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(
    page.getByRole("button", { name: "Normal recording", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("analytics-desktop.png"),
    fullPage: true,
  });
  await page
    .getByRole("combobox", { name: "Activity user", exact: true })
    .click();
  await page.getByRole("option", { name: /Alex Morgan/ }).click();
  await expect
    .poll(() =>
      requests.some(
        (request) =>
          request.includes("/adoption?") &&
          request.includes(`user_id=${userId}`),
      ),
    )
    .toBeTruthy();
  await expect
    .poll(() =>
      requests.some(
        (request) =>
          request.includes("feature=reprocessing") &&
          request.includes(`user_id=${userId}`),
      ),
    )
    .toBeTruthy();
  await page.getByRole("button", { name: "Reset exploration" }).click();
  await expect(page.getByLabel("Activity start date")).toBeVisible();
  await page.evaluate(() => (window as any).setAnalyticsDays(7));
  await expect(page.getByLabel("Activity start date")).toHaveValue(
    "2026-10-02",
  );
  expect(
    requests
      .filter((request) => request.includes("/adoption?"))
      .every((request) => request.includes("business_unit_id=unit-a")),
  ).toBeTruthy();
  expect(errors).toEqual([]);
  expect(
    requests.some((request) => request.includes("/analytics/activity")),
  ).toBeFalsy();
});

test("editor analytics remain aggregate-only and responsive in dark mode", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { requests, errors } = await mountExplorer(page, { isAdmin: false });
  await page.evaluate(() => document.documentElement.classList.add("dark"));
  await expect(
    page.getByRole("heading", { name: "Feature usage", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Recent activity" }),
  ).toHaveCount(0);
  expect(
    requests.some((request) => request.includes("/analytics/activity")),
  ).toBeFalsy();
  expect(requests.some((request) => request.includes("user_id="))).toBeFalsy();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page
    .getByRole("button", { name: "Analysis chat", exact: true })
    .click();
  await expect(
    page.getByRole("img", {
      name: "Daily users for Analysis chat",
      exact: true,
    }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: testInfo.outputPath("analytics-mobile-dark.png"),
    fullPage: true,
  });
  expect(errors).toEqual([]);
});

test("missing coverage stays unknown and unavailable features cannot be drilled into", async ({
  page,
}, testInfo) => {
  const { requests } = await mountExplorer(page, { unknown: true });
  await expect(page.getByText("No usage data").first()).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Teams import", exact: true }),
  ).toBeDisabled();
  const normal = page.getByRole("row").filter({
    has: page.getByRole("button", { name: "Normal recording", exact: true }),
  });
  await expect(normal.getByRole("cell").nth(0)).toHaveText("\u2014");
  await expect(normal.getByRole("cell").nth(1)).toHaveText("\u2014");
  expect(
    requests.some((request) => request.includes("/analytics/activity")),
  ).toBeFalsy();
  await page.screenshot({
    path: testInfo.outputPath("analytics-unknown.png"),
    fullPage: true,
  });
});

test("observed zero usage is shown as zero, and dates and search remain usable", async ({
  page,
}) => {
  await mountExplorer(page);
  await page.route("**/api/v1/analytics/adoption?**", async (route) => {
    const url = new URL(route.request().url());
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        start_date: url.searchParams.get("start_date"),
        end_date: url.searchParams.get("end_date"),
        coverage,
        successful_users: 0,
        total_uses: 0,
        trends: [],
        features: [
          {
            ...featureRows[0],
            successful_users: 0,
            total_uses: 0,
            repeat_users: 0,
          },
        ],
      }),
    });
  });
  await page.getByLabel("Activity start date").fill("2026-10-01");
  const normal = page.getByRole("row").filter({
    has: page.getByRole("button", { name: "Normal recording", exact: true }),
  });
  await expect(normal.getByRole("cell").nth(0)).toHaveText("0");
  await expect(normal.getByRole("cell").nth(1)).toHaveText("0");
  await page
    .getByRole("button", { name: "Normal recording", exact: true })
    .click();
  await expect(
    page.getByText(
      "No daily usage data for this feature in the selected period.",
    ),
  ).toBeVisible();
  await page.getByLabel("Search features").fill("missing feature");
  await expect(page.getByText("No matching features.")).toBeVisible();
});
