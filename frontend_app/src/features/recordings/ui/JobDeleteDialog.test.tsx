import { useState } from "react";
import {
  QueryClient,
  QueryClientProvider,
  QueryObserver,
} from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";
import { toast } from "sonner";
import { recordingsKeys } from "../data/keys";
import { usePermanentlyDeleteRecording, useRestoreRecording } from "../data/commands/lifecycle";
import { JobDeleteDialog } from "./JobDeleteDialog";
import { queryClient as applicationClient } from "@/app/providers/query-client";

const mocks = vi.hoisted(() => ({
  remove: vi.fn(),
  restore: vi.fn(),
  permanent: vi.fn(),
  operation: null as any,
}));
vi.mock("@/shared/session/lib/auth-token", () => ({
  getAccessToken: () => Promise.resolve(null),
  AuthInteractionRequiredError: class extends Error {},
}));
vi.mock("@/lib/toast-utils", () => ({ fileToasts: { deleted: vi.fn() } }));
vi.mock("@/hooks/useUndoManager", () => ({
  useUndoManager: () => ({
    registerOperation: (operation: any) => {
      mocks.operation = operation;
      return operation.revert;
    },
  }),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const server = setupServer(
  http.delete("*/api/v1/admin/jobs/:jobId/permanent", async ({ params }) => {
    try { return HttpResponse.json(await mocks.permanent(params.jobId)); }
    catch { return HttpResponse.json({ detail: "Forbidden" }, { status: 403 }); }
  }),
  http.delete("*/api/v1/jobs/:jobId", async ({ params }) => {
    try { return HttpResponse.json(await mocks.remove(params.jobId)); }
    catch { return HttpResponse.json({ detail: "Forbidden" }, { status: 403 }); }
  }),
  http.post("*/api/v1/jobs/:jobId/restore", async ({ params }) => {
    try { return HttpResponse.json(await mocks.restore(params.jobId)); }
    catch { return HttpResponse.json({ detail: "Forbidden" }, { status: 403 }); }
  }),
);
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterAll(() => server.close());
afterEach(() => {
  cleanup();
  applicationClient.clear();
  vi.clearAllMocks();
});
it("calls the detail page's success handler after closing unmounts the dialog", async () => {
  const client = new QueryClient();
  const success = vi.fn();
  let finishDelete!: () => void;
  mocks.remove.mockImplementationOnce(() => new Promise<void>((resolve) => {
    finishDelete = resolve;
  }));
  function DetailPage() {
    const [open, setOpen] = useState(true);
    return open && (
      <JobDeleteDialog
        isOpen={open}
        onOpenChange={setOpen}
        jobId="job-1"
        onDeleteSuccess={success}
      />
    );
  }
  render(<QueryClientProvider client={client}><DetailPage /></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Delete Recording" }));
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  await waitFor(() => expect(finishDelete).toBeDefined());
  expect(success).not.toHaveBeenCalled();
  act(() => { finishDelete(); });
  await waitFor(() => expect(success).toHaveBeenCalledOnce());
  client.clear();
});

it("refreshes lists without refetching deleted or other details, and restores reads on undo", async () => {
  const client = new QueryClient({
    mutationCache: applicationClient.getMutationCache(),
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const deletedRead = vi.fn(async () => ({
    id: "deleted",
    status: "analysing",
  }));
  const otherRead = vi.fn(async () => ({ id: "other", status: "analysing" }));
  const listRead = vi.fn(async () => []);
  client.setQueryData(recordingsKeys.single("deleted"), {
    id: "deleted",
    status: "analysing",
  });
  client.setQueryData(recordingsKeys.single("other"), {
    id: "other",
    status: "analysing",
  });
  client.setQueryData(recordingsKeys.list(), []);
  const otherLists = [recordingsKeys.teamsImports("user-1"), recordingsKeys.sharedJobs(3), recordingsKeys.adminAllJobs(2), recordingsKeys.deletedJobs(2)];
  for (const key of otherLists) client.setQueryData(key, { jobs: [{ id: "deleted" }, { id: "other" }] });
  const observers = [
    new QueryObserver(client, {
      queryKey: recordingsKeys.single("deleted"),
      queryFn: deletedRead,
      enabled: (query) => !(query.state.data as any)?.deleted,
    }),
    new QueryObserver(client, {
      queryKey: recordingsKeys.single("other"),
      queryFn: otherRead,
    }),
    new QueryObserver(client, {
      queryKey: recordingsKeys.list(),
      queryFn: listRead,
    }),
  ];
  const stop = observers.map((observer) => observer.subscribe(() => {}));
  mocks.remove.mockResolvedValue({});
  mocks.restore.mockResolvedValue({});
  const success = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <JobDeleteDialog
        isOpen
        onOpenChange={() => {}}
        jobId="deleted"
        onDeleteSuccess={success}
      />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Delete Recording" }));
  await waitFor(() => expect(success).toHaveBeenCalledOnce());
  expect(deletedRead).not.toHaveBeenCalled();
  expect(otherRead).not.toHaveBeenCalled();
  await waitFor(() => expect(listRead).toHaveBeenCalledOnce());
  expect(client.getQueryData(recordingsKeys.single("deleted"))).toMatchObject({
    deleted: true,
  });
  for (const key of otherLists) expect(client.getQueryState(key)?.isInvalidated).toBe(true);
  await mocks.operation.revert();
  await waitFor(() => expect(deletedRead).toHaveBeenCalled());
  expect(mocks.restore).toHaveBeenCalledWith("deleted");
  expect(otherRead).not.toHaveBeenCalled();
  stop.forEach((unsubscribe) => unsubscribe());
  client.clear();
});

it("preserves cached access after a permission failure", async () => {
  const client = new QueryClient({ mutationCache: applicationClient.getMutationCache() });
  const recording = { id: "job-1", status: "completed" };
  client.setQueryData(recordingsKeys.single("job-1"), recording);
  mocks.remove.mockRejectedValue(new Error("Forbidden"));
  mocks.operation = null;
  const success = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <JobDeleteDialog
        isOpen
        onOpenChange={() => {}}
        jobId="job-1"
        onDeleteSuccess={success}
      />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Delete Recording" }));
  await waitFor(() => expect(mocks.remove).toHaveBeenCalledOnce());
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Delete Recording" }),
    ).not.toBeDisabled(),
  );
  expect(client.getQueryData(recordingsKeys.single("job-1"))).toEqual(
    recording,
  );
  expect(success).not.toHaveBeenCalled();
  expect(mocks.operation).toBeNull();
  expect(toast.error).toHaveBeenCalledOnce();
  client.clear();
});

it("aborts an active deleted-job request without reverting the tombstone", async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  let signal: AbortSignal | undefined;
  client.setQueryData(recordingsKeys.single("job-1"), {
    id: "job-1",
    status: "analysing",
  });
  const observer = new QueryObserver(client, {
    queryKey: recordingsKeys.single("job-1"),
    queryFn: ({ signal: requestSignal }) => {
      signal = requestSignal;
      return new Promise(() => {});
    },
    enabled: (query) => !(query.state.data as any)?.deleted,
  });
  const stop = observer.subscribe(() => {});
  await waitFor(() => expect(signal).toBeDefined());
  mocks.remove.mockResolvedValue({});
  const success = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <JobDeleteDialog
        isOpen
        onOpenChange={() => {}}
        jobId="job-1"
        onDeleteSuccess={success}
      />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Delete Recording" }));
  await waitFor(() => expect(success).toHaveBeenCalledOnce());
  expect(signal?.aborted).toBe(true);
  expect(client.getQueryData(recordingsKeys.single("job-1"))).toMatchObject({
    deleted: true,
  });
  stop();
  client.clear();
});

it("preserves the tombstone and reports one outcome when restoration is denied", async () => {
  const client = new QueryClient({ mutationCache: applicationClient.getMutationCache() });
  const deleted = { id: "job-1", deleted: true };
  client.setQueryData(recordingsKeys.single("job-1"), deleted);
  mocks.restore.mockRejectedValue(new Error("Forbidden"));
  const { result } = renderHook(useRestoreRecording, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  await act(async () => { await expect(result.current.mutateAsync("job-1")).rejects.toThrow(); });
  expect(client.getQueryData(recordingsKeys.single("job-1"))).toEqual(deleted);
  expect(client.getQueryState(recordingsKeys.single("job-1"))?.isInvalidated).toBe(false);
  expect(toast.error).toHaveBeenCalledOnce();
  client.clear();
});

for (const forbidden of [false, true]) {
  it(`permanent deletion ${forbidden ? "preserves caches when denied" : "clears target resources and refreshes every list"}`, async () => {
    const client = new QueryClient({ mutationCache: applicationClient.getMutationCache() });
    const target = { id: "job-1", deleted: true };
    const lists = [recordingsKeys.teamsImports("user-1"), recordingsKeys.list(), recordingsKeys.sharedJobs(2), recordingsKeys.adminAllJobs(2), recordingsKeys.deletedJobs(2)];
    const resources = [recordingsKeys.transcription("job-1"), recordingsKeys.analysisHistory("job-1"), recordingsKeys.jobSharingInfo("job-1")];
    client.setQueryData(recordingsKeys.single("job-1"), target);
    client.setQueryData(recordingsKeys.single("other"), { id: "other" });
    for (const key of lists) client.setQueryData(key, { jobs: [target] });
    for (const key of resources) client.setQueryData(key, { content: "retained on failure" });
    if (forbidden) mocks.permanent.mockRejectedValue(new Error("Forbidden"));
    else mocks.permanent.mockResolvedValue({});
    const { result } = renderHook(usePermanentlyDeleteRecording, {
      wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
    });
    await act(async () => {
      if (forbidden) await expect(result.current.mutateAsync("job-1")).rejects.toThrow();
      else await result.current.mutateAsync("job-1");
    });
    expect(mocks.permanent).toHaveBeenCalledWith("job-1");
    expect(client.getQueryData(recordingsKeys.single("job-1"))).toEqual(target);
    for (const key of resources) expect(client.getQueryData(key)).toEqual(forbidden ? { content: "retained on failure" } : undefined);
    for (const key of lists) expect(client.getQueryState(key)?.isInvalidated).toBe(!forbidden);
    expect(client.getQueryState(recordingsKeys.single("other"))?.isInvalidated).toBe(false);
    expect(toast.error).toHaveBeenCalledTimes(forbidden ? 1 : 0);
    expect(toast.success).toHaveBeenCalledTimes(forbidden ? 0 : 1);
    client.clear();
  });
}
