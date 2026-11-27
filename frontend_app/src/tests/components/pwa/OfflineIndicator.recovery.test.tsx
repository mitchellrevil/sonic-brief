import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { OfflineIndicator } from "@/components/pwa/OfflineIndicator";

const mocks = vi.hoisted(() => ({
  retry: vi.fn(),
  needed: vi.fn(),
  start: vi.fn(),
  trigger: vi.fn(),
  watch: vi.fn(),
}));
vi.mock("@/lib/pwa-queue", () => ({
  getRetainedRecordingCount: () => Promise.resolve(1),
  getQueueStats: () =>
    Promise.resolve({ pending: 0, failed: 1, retryable: 0, totalSize: 10 }),
  retryFailedRecordings: mocks.retry,
}));
vi.mock("@/features/recordings/data/sync-service", () => ({
  isSyncNeeded: mocks.needed,
  startSync: mocks.start,
}));
vi.mock("@/lib/sync-coordinator", () => ({
  isSyncInProgress: () => false,
  triggerSyncDebounced: mocks.trigger,
}));
vi.mock("@/lib/online-status", () => ({ watchOnlineStatus: mocks.watch }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

describe("retained upload banner recovery", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.watch.mockImplementation(() => () => {});
    mocks.needed.mockResolvedValue(false);
    mocks.start.mockResolvedValue({
      success: 0,
      failed: 1,
      total: 1,
      errors: [],
    });
    mocks.trigger.mockImplementation(
      (_source: string, work: () => Promise<unknown>) => work(),
    );
    mocks.retry.mockImplementation(() => {
      mocks.needed.mockResolvedValue(true);
      return Promise.resolve();
    });
  });

  it("Upload Now re-enables an exhausted source before checking automatic eligibility", async () => {
    render(<OfflineIndicator />);
    const button = await screen.findByRole("button", { name: "Upload Now" });
    expect(mocks.retry).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(mocks.start).toHaveBeenCalledOnce());
    expect(mocks.retry).toHaveBeenCalledOnce();
    expect(mocks.retry.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.needed.mock.invocationCallOrder[0],
    );
  });

  it("automatic reconnection leaves the exhausted retry cycle unchanged", async () => {
    render(<OfflineIndicator />);
    await screen.findByRole("button", { name: "Upload Now" });
    const onlineChanged = mocks.watch.mock.calls.at(-1)?.[0] as (
      online: boolean,
    ) => void;
    onlineChanged(true);
    await waitFor(() => expect(mocks.trigger).toHaveBeenCalled());
    expect(mocks.retry).not.toHaveBeenCalled();
  });
});
