import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { toast } from "sonner";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import type { PropsWithChildren } from "react";
import { RecordingNameEditor } from "@/features/recordings/ui/RecordingNameEditor";
import { recordingsKeys } from "@/features/recordings/data/keys";
import { useRenameRecording } from "@/features/recordings/data/commands/rename";
import { queryClient as client } from "@/app/providers/query-client";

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
const target = { id: "target", displayname: "Old name", status: "completed" };
const other = {
  id: "other",
  displayname: "Other recording",
  status: "completed",
};

it("renames every supported name-bearing cache while preserving unrelated recordings and metadata", async () => {
  const requests: Array<unknown> = [];
  server.use(
    http.patch("*/api/v1/jobs/target", async ({ request }) => {
      requests.push(await request.json());
      return HttpResponse.json({ status: "success" });
    }),
  );
  const cases = [
    {
      key: recordingsKeys.teamsImports("user-1"),
      data: [target, other],
      expected: [{ ...target, displayname: "New name" }, other],
    },
    {
      key: recordingsKeys.single("target"),
      data: target,
      expected: { ...target, displayname: "New name" },
    },
    {
      key: recordingsKeys.list(),
      data: { jobs: [target, other], count: 2 },
      expected: {
        jobs: [{ ...target, displayname: "New name" }, other],
        count: 2,
      },
    },
    {
      key: recordingsKeys.list(2),
      data: [other, target],
      expected: [other, { ...target, displayname: "New name" }],
    },
    {
      key: recordingsKeys.infinite(),
      data: { pages: [{ jobs: [target, other], count: 2 }], pageParams: [1] },
      expected: {
        pages: [
          { jobs: [{ ...target, displayname: "New name" }, other], count: 2 },
        ],
        pageParams: [1],
      },
    },
    {
      key: recordingsKeys.sharedJobs(2, 10, "name", "owned"),
      data: {
        shared_jobs: [target],
        owned_jobs_shared_with_others: [other, target],
        count: 3,
      },
      expected: {
        shared_jobs: [{ ...target, displayname: "New name" }],
        owned_jobs_shared_with_others: [
          other,
          { ...target, displayname: "New name" },
        ],
        count: 3,
      },
    },
    {
      key: recordingsKeys.adminAllJobs(),
      data: { jobs: [target, other], count: 2 },
      expected: {
        jobs: [{ ...target, displayname: "New name" }, other],
        count: 2,
      },
    },
    {
      key: recordingsKeys.deletedJobs(),
      data: {
        deleted_jobs: [{ ...target, display_name: "Old alias" }],
        total_count: 1,
      },
      expected: {
        deleted_jobs: [
          { ...target, displayname: "New name", display_name: "New name" },
        ],
        total_count: 1,
      },
    },
  ];
  for (const { key, data } of cases) client.setQueryData(key, data);
  const untouched = [
    recordingsKeys.single("other"),
    recordingsKeys.transcription("target"),
    recordingsKeys.analysisHistory("target"),
    recordingsKeys.analysisSuggestions("target"),
    recordingsKeys.jobSharingInfo("target"),
    ["unrelated"],
  ];
  for (const key of untouched) client.setQueryData(key, other);
  const { result } = renderHook(() => useRenameRecording("target"), {
    wrapper,
  });
  await act(() => result.current.mutateAsync("  New name  "));
  expect(requests).toEqual([{ displayname: "New name" }]);
  for (const { key, expected } of cases) {
    expect(client.getQueryData(key)).toEqual(expected);
    expect(client.getQueryState(key)?.isInvalidated).toBe(true);
  }
  for (const key of untouched) {
    expect(client.getQueryData(key)).toBe(other);
    expect(client.getQueryState(key)?.isInvalidated).toBe(false);
  }
  expect(toast.success).toHaveBeenCalledExactlyOnceWith(
    "Job name updated successfully",
  );
  expect(toast.error).not.toHaveBeenCalled();
});

it("cancels an older read before publishing the confirmed name", async () => {
  server.use(http.patch("*/api/v1/jobs/target", () => HttpResponse.json({})));
  const key = recordingsKeys.single("target");
  client.setQueryData(key, target);
  let readSignal: AbortSignal | undefined;
  const read = client
    .fetchQuery({
      queryKey: key,
      staleTime: 0,
      queryFn: ({ signal }) => {
        readSignal = signal;
        return new Promise(() => {});
      },
    })
    .catch(() => undefined);
  const { result } = renderHook(() => useRenameRecording("target"), {
    wrapper,
  });
  await act(() => result.current.mutateAsync("Confirmed name"));
  await read;
  expect(readSignal?.aborted).toBe(true);
  expect(client.getQueryData(key)).toEqual({
    ...target,
    displayname: "Confirmed name",
  });
});

it("leaves caches unchanged and the editor open for retry after a permission failure, with one toast", async () => {
  let forbidden = true;
  server.use(
    http.patch("*/api/v1/jobs/target", () =>
      HttpResponse.json(forbidden ? { detail: "Forbidden" } : {}, {
        status: forbidden ? 403 : 200,
      }),
    ),
  );
  client.setQueryData(recordingsKeys.single("target"), target);
  client.setQueryData(recordingsKeys.list(), { jobs: [target, other] });
  render(<RecordingNameEditor job={target} />, { wrapper });
  fireEvent.click(screen.getByRole("button", { name: "Edit name: Old name" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Display name" }), {
    target: { value: "Retry name" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save name" }));
  await waitFor(() =>
    expect(screen.getByRole("textbox")).toHaveAttribute("aria-invalid", "true"),
  );
  expect(screen.getByRole("textbox")).toHaveValue("Retry name");
  expect(client.getQueryData(recordingsKeys.single("target"))).toEqual(target);
  expect(client.getQueryData(recordingsKeys.list())).toEqual({
    jobs: [target, other],
  });
  expect(toast.error).toHaveBeenCalledExactlyOnceWith(
    "Failed to update job name",
  );
  expect(toast.success).not.toHaveBeenCalled();
  forbidden = false;
  fireEvent.click(screen.getByRole("button", { name: "Save name" }));
  await waitFor(() =>
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument(),
  );
  expect(toast.success).toHaveBeenCalledOnce();
});
