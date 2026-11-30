import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { ActivityDashboard } from "@/features/analytics/ui/ActivityDashboard";
import { Route } from "@/routes/_layout/admin/users/$userId";
import { USER_ANALYTICS_API, USER_MANAGEMENT_API } from "@/shared/api/constants";
import { PermissionLevel } from "@/types/permissions";

// Keep directory queries, user selection, analytics, composition and routing real.
// Session acquisition and the unrelated template catalogue are outside this contract.
vi.mock("@/shared/session/lib/auth-token", () => ({
  getAccessToken: () => Promise.resolve(null), AuthInteractionRequiredError: class extends Error {},
}));
vi.mock("@/shared/data/templates", () => ({
  useTemplates: () => ({ templates: [], folders: [], isLoading: false }),
}));
vi.mock("@/components/auth/PermissionGuard", () => ({
  PermissionGuard: ({ children }: { children: ReactNode }) => children,
}));

const server = setupServer();
const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
const user = { id: "user-42", name: "Ada Example", email: "ada@example.test", permission: PermissionLevel.USER };
const report = {
  start_date: "2026-11-01", end_date: "2026-11-16", successful_users: 1, total_uses: 2,
  coverage: { status: "observed", collection_started_at: null, fresh_through: null, history_note: "" },
  features: [], trends: [],
};
const scrollDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");
beforeAll(() => {
  // jsdom has no layout/scrolling; selection and HTTP behavior remain real.
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: () => {} });
  server.listen({ onUnhandledFrame: "error" });
});
afterEach(() => { cleanup(); client.clear(); server.resetHandlers(); });
afterAll(() => {
  server.close();
  if (scrollDescriptor) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", scrollDescriptor);
  else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
});

it("searches the real directory and scopes analytics to the selected user, then clears the selection", async () => {
  const searches: Array<string | null> = [];
  const selectedUsers: Array<string | null> = [];
  server.use(
    http.get(`*${USER_MANAGEMENT_API}/search`, ({ request }) => {
      const url = new URL(request.url);
      searches.push(url.searchParams.get("query"));
      expect(url.searchParams.get("limit")).toBe("20");
      return HttpResponse.json({ status: "success", users: url.searchParams.get("query") === "ada" ? [user] : [], total: 1, offset: 0, limit: 20, has_more: false });
    }),
    http.get("*/api/v1/analytics/adoption", ({ request }) => {
      selectedUsers.push(new URL(request.url).searchParams.get("user_id"));
      return HttpResponse.json(report);
    }),
  );
  render(<QueryClientProvider client={client}><ActivityDashboard isAdmin /></QueryClientProvider>);
  await waitFor(() => expect(selectedUsers).toEqual([null]));
  await userEvent.click(screen.getByRole("combobox", { name: "Activity user" }));
  await userEvent.type(screen.getByPlaceholderText("Search users by email or name..."), "ada");
  await userEvent.click(await screen.findByRole("option", { name: /ada@example.test/i }));
  await waitFor(() => expect(selectedUsers).toEqual([null, user.id]));
  expect(searches).toContain("ada");
  expect(screen.getByRole("combobox", { name: "Activity user" })).toHaveTextContent(user.name);
  await userEvent.click(screen.getByRole("combobox", { name: "Activity user" }));
  await userEvent.click(screen.getByRole("option", { name: "All users" }));
  expect(screen.getByRole("combobox", { name: "Activity user" })).toHaveTextContent("All users");
  const activeQueries = client.getQueryCache().findAll({ queryKey: ["activity-adoption"], type: "active" });
  expect(activeQueries).toHaveLength(1);
  expect(activeQueries[0].queryKey[1]).toMatchObject({ user_id: undefined });
});

it("loads the management route and composes directory details with analytics for that same user", async () => {
  const activityUsers: Array<string | null> = [];
  const analyticsUsers: Array<string | ReadonlyArray<string> | undefined> = [];
  server.use(
    http.get(`*${USER_MANAGEMENT_API}/:id`, ({ params }) => {
      expect(params.id).toBe(user.id);
      return HttpResponse.json({ status: 200, user });
    }),
    http.get(`*${USER_ANALYTICS_API}/:id/analytics`, ({ params }) => {
      analyticsUsers.push(params.id);
      return HttpResponse.json({ analytics: {} });
    }),
    http.get(`*${USER_ANALYTICS_API}/:id/minutes`, ({ params }) => {
      expect(params.id).toBe(user.id);
      return HttpResponse.json({ total_minutes: 90, total_records: 3 });
    }),
    http.get("*/api/v1/analytics/adoption", ({ request }) => {
      activityUsers.push(new URL(request.url).searchParams.get("user_id"));
      return HttpResponse.json(report);
    }),
  );
  const root = createRootRoute();
  const layout = createRoute({ getParentRoute: () => root, id: "_layout" });
  const detail = createRoute({ getParentRoute: () => layout, path: "admin/users/$userId", component: Route.options.component });
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([detail])]),
    history: createMemoryHistory({ initialEntries: [`/admin/users/${user.id}`] }),
  });
  await router.load();
  render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>);
  expect(await screen.findByText(user.email)).toBeInTheDocument();
  await waitFor(() => expect(activityUsers).toEqual([user.id]));
  expect(analyticsUsers).toEqual([user.id]);
  expect(screen.queryByRole("combobox", { name: "Activity user" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("tab", { name: "Transcription" }));
  expect(await screen.findByText("1h 30m")).toBeInTheDocument();
  expect(screen.getByText("30m")).toBeInTheDocument();
  expect(screen.getByText("3")).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "Security & Access" })).toBeInTheDocument();
});
