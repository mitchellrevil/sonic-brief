import { QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { toast } from "sonner";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import type { PropsWithChildren } from "react";
import { queryClient as client } from "@/app/providers/query-client";
import { announcementKeys } from "@/features/announcements/data/keys";
import { useReprocessJobMutation } from "@/features/recordings/data/commands/reprocess";
import {
  useShareRecording,
  useUnshareRecording,
} from "@/features/recordings/data/commands/sharing";
import { recordingsKeys } from "@/features/recordings/data/keys";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/shared/session/lib/auth-token", () => ({
  getAccessToken: () => Promise.resolve(null),
  AuthInteractionRequiredError: class extends Error {},
}));

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterAll(() => server.close());
afterEach(() => {
  cleanup();
  client.clear();
  server.resetHandlers();
  vi.clearAllMocks();
});
const wrapper = ({ children }: PropsWithChildren) => (
  <QueryClientProvider client={client}>{children}</QueryClientProvider>
);
const target = {
  id: "target",
  displayname: "Original",
  status: "completed",
  analysis_in_progress: false,
};
const other = { id: "other", displayname: "Unrelated", status: "completed" };
const lists = [
  recordingsKeys.teamsImports("user-1"),
  recordingsKeys.list(),
  recordingsKeys.infinite(),
  recordingsKeys.sharedJobs(3),
  recordingsKeys.adminAllJobs(2),
  recordingsKeys.deletedJobs(2),
];
const resources = [
  recordingsKeys.transcription("target"),
  recordingsKeys.analysisHistory("target"),
  recordingsKeys.analysisSuggestions("target"),
];

function seed() {
  client.setQueryData(recordingsKeys.single("target"), target);
  client.setQueryData(recordingsKeys.single("other"), other);
  for (const key of lists) client.setQueryData(key, { jobs: [target, other] });
  for (const key of resources)
    client.setQueryData(key, { content: "Keep this content" });
  client.setQueryData(recordingsKeys.jobSharingInfo("target"), {
    shared_with: [],
  });
  client.setQueryData(announcementKeys.list(), []);
}

for (const operation of ["grant", "update", "revoke"] as const) {
  for (const forbidden of [false, true]) {
    it(`${operation} ${forbidden ? "preserves all caches on a permission failure" : "refreshes every access view without touching other recordings"} and reports one outcome`, async () => {
      seed();
      const requests: Array<{ method: string; body: unknown }> = [];
      const respond = async (request: Request) => {
        requests.push({
          method: request.method,
          body: request.method === "POST" ? await request.json() : null,
        });
        return HttpResponse.json(
          forbidden ? { detail: "Forbidden" } : { status: "success" },
          { status: forbidden ? 403 : 200 },
        );
      };
      server.use(
        http.post("*/api/v1/jobs/target/share", ({ request }) =>
          respond(request),
        ),
        http.delete("*/api/v1/jobs/target/share/:email", ({ request }) =>
          respond(request),
        ),
      );
      const { result } = renderHook(
        () => ({
          grant: useShareRecording("target", "Recording"),
          update: useShareRecording("target", "Recording", {
            permissionUpdate: true,
          }),
          revoke: useUnshareRecording("target"),
        }),
        { wrapper },
      );
      const request = {
        shared_user_email: "colleague@example.test",
        permission_level: "edit" as const,
      };
      const run = () =>
        operation === "revoke"
          ? result.current.revoke.mutateAsync(request.shared_user_email)
          : result.current[operation].mutateAsync(request);
      await act(async () => {
        if (forbidden) await expect(run()).rejects.toThrow();
        else await run();
      });
      expect(requests).toEqual([
        {
          method: operation === "revoke" ? "DELETE" : "POST",
          body: operation === "revoke" ? null : request,
        },
      ]);
      for (const key of [
        ...lists,
        recordingsKeys.single("target"),
        recordingsKeys.jobSharingInfo("target"),
      ]) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(!forbidden);
      }
      for (const key of [...resources, recordingsKeys.single("other")]) {
        expect(client.getQueryState(key)?.isInvalidated).toBe(false);
      }
      expect(client.getQueryData(recordingsKeys.single("other"))).toEqual(
        other,
      );
      expect(client.getQueryData(recordingsKeys.single("target"))).toEqual(
        target,
      );
      expect(client.getQueryState(announcementKeys.list())?.isInvalidated).toBe(
        !forbidden && operation !== "revoke",
      );
      expect(toast.error).toHaveBeenCalledTimes(forbidden ? 1 : 0);
      expect(toast.success).toHaveBeenCalledTimes(forbidden ? 0 : 1);
    });
  }
}

for (const createNewJob of [false, true]) {
  it(`refreshes processing resources and lists after reprocessing (new job: ${createNewJob})`, async () => {
    seed();
    server.use(
      http.post("*/api/v1/jobs/target/reprocess", () =>
        HttpResponse.json({ status: "success", job_id: "target" }),
      ),
    );
    const { result } = renderHook(useReprocessJobMutation, { wrapper });
    await act(() =>
      result.current.mutateAsync({
        jobId: "target",
        request: { create_new_job: createNewJob },
      }),
    );
    for (const key of [
      ...lists,
      ...resources,
      recordingsKeys.single("target"),
      recordingsKeys.jobSharingInfo("target"),
    ]) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(
      client.getQueryState(recordingsKeys.single("other"))?.isInvalidated,
    ).toBe(false);
    expect(client.getQueryData(recordingsKeys.single("target"))).toMatchObject({
      status: createNewJob ? "completed" : "analysing",
    });
    expect(toast.success).toHaveBeenCalledOnce();
    expect(toast.error).not.toHaveBeenCalled();
  });
}

it("rolls back only processing fields after failure, preserving a concurrent rename", async () => {
  seed();
  let fail!: () => void;
  server.use(
    http.post("*/api/v1/jobs/target/reprocess", async () => {
      await new Promise<void>((resolve) => {
        fail = resolve;
      });
      return HttpResponse.json({ detail: "Forbidden" }, { status: 403 });
    }),
  );
  const { result } = renderHook(useReprocessJobMutation, { wrapper });
  let outcome: Promise<unknown>;
  act(() => {
    outcome = result.current
      .mutateAsync({ jobId: "target", request: {} })
      .catch((error: unknown) => error);
  });
  await waitFor(() => expect(fail).toBeDefined());
  expect(client.getQueryData(recordingsKeys.single("target"))).toMatchObject({
    status: "analysing",
    analysis_in_progress: true,
  });
  client.setQueryData(recordingsKeys.single("target"), {
    ...target,
    displayname: "Renamed during processing",
    status: "analysing",
    analysis_in_progress: true,
  });
  await act(async () => {
    fail();
    await outcome;
  });
  expect(client.getQueryData(recordingsKeys.single("target"))).toEqual({
    ...target,
    displayname: "Renamed during processing",
  });
  expect(client.getQueryData(recordingsKeys.single("other"))).toEqual(other);
  for (const key of lists)
    expect(client.getQueryState(key)?.isInvalidated).toBe(false);
  expect(toast.error).toHaveBeenCalledOnce();
  expect(toast.success).not.toHaveBeenCalled();
});
