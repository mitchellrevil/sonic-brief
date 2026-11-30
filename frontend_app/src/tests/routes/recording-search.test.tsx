import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";
import type { ReactNode } from "react";
import { Route } from "@/routes/_layout/audio-recordings/$id";
import {
  buildLoginRedirectUrl,
  getRedirectPathFromSearch,
} from "@/features/auth/lib/navigation";

vi.mock("@/components/auth/PermissionGuard", () => ({
  PermissionGuard: ({ children }: { children: ReactNode }) => children,
}));

vi.mock(
  "@/features/recordings/ui/RecordingDetails/RecordingDetailsPage",
  () => ({
    RecordingDetailsPage: ({ backTo }: { backTo: string }) => (
      <a href={backTo}>Back to recordings</a>
    ),
  }),
);

const recordingPath = "/audio-recordings/035d9ab5-4f76-4306-8017-38de847e84e4";
vi.mock("@/workflows/recording-library/ui/TeamsMeetingPreviewPage", () => ({
  TeamsMeetingPreviewPage: ({ meetingId }: { meetingId: string }) => <div>Teams preview: {meetingId}</div>,
}));

async function openRecording(search: string, path = recordingPath) {
  const root = createRootRoute();
  const layout = createRoute({ getParentRoute: () => root, id: "_layout" });
  const recording = createRoute({
    getParentRoute: () => layout,
    path: "audio-recordings/$id",
    component: Route.options.component,
    validateSearch: Route.options.validateSearch,
  });
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([recording])]),
    history: createMemoryHistory({ initialEntries: [path + search] }),
  });
  await router.load();
  render(<RouterProvider router={router} />);
  return router;
}

afterEach(cleanup);

describe("recording link navigation", () => {
  it("routes meeting IDs to the combined workflow without rendering persisted-recording details", async () => {
    await openRecording("?from=files", "/audio-recordings/teams%3Ameeting-1");
    expect(await screen.findByText("Teams preview: meeting-1")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Back to recordings" })).not.toBeInTheDocument();
  });
  it.each([
    ["", "/audio-recordings"],
    ["?from=files", "/audio-recordings"],
    ["?from=shared", "/audio-recordings/shared"],
    ["?from=all-files", "/admin/all-jobs"],
    ["?from=files?from=files", "/audio-recordings"],
    ["?from=shared?from=shared", "/audio-recordings"],
    ["?from=files&from=files", "/audio-recordings"],
    ["?from=shared&from=all-files", "/audio-recordings"],
    ["?from=", "/audio-recordings"],
    ["?from=unsupported", "/audio-recordings"],
    ["?from=null", "/audio-recordings"],
    ["?from=42", "/audio-recordings"],
    ["?from=%7B%22nested%22%3Atrue%7D", "/audio-recordings"],
  ])("opens %s with back link %s", async (search, backTo) => {
    const router = await openRecording(search);

    expect(
      await screen.findByRole("link", { name: "Back to recordings" }),
    ).toHaveAttribute("href", backTo);
    expect(router.state.matches.at(-1)?.params).toMatchObject({
      id: "035d9ab5-4f76-4306-8017-38de847e84e4",
    });
  });

  it("does not accumulate query parameters on repeated navigation or reload", async () => {
    const router = await openRecording("?from=files?from=files");

    for (let visit = 0; visit < 3; visit++) {
      await router.navigate({
        to: "/audio-recordings/$id",
        params: { id: "035d9ab5-4f76-4306-8017-38de847e84e4" },
        search: { from: "shared" },
      });
      await router.load();
      expect(router.state.location.href).toBe(recordingPath + "?from=shared");
    }
  });

  it("opens the recording after a sign-in return with the malformed query", async () => {
    const target = recordingPath + "?from=files?from=files";
    const loginUrl = new URL(
      buildLoginRedirectUrl(target),
      window.location.origin,
    );
    const destination = getRedirectPathFromSearch(loginUrl.search);
    expect(destination).toBe(target);

    const router = await openRecording(
      destination!.slice(recordingPath.length),
    );
    expect(router.state.matches.at(-1)?.status).toBe("success");
    expect(
      await screen.findByRole("link", { name: "Back to recordings" }),
    ).toHaveAttribute("href", "/audio-recordings");
  });
});
