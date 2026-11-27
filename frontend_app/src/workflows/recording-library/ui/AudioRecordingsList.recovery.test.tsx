import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { queuedFileEntry } from "../data/file-entry";
import { AudioRecordingsList } from "./AudioRecordingsList";
import type { ReactNode } from "react";
import type { QueuedRecording } from "@/lib/pwa-queue";

const mocks = vi.hoisted(() => ({
  retry: vi.fn(),
  remove: vi.fn(),
  sync: vi.fn(),
  busy: vi.fn(),
}));
vi.mock("@/lib/pwa-queue", () => ({
  retryFailedRecordings: mocks.retry,
  removeQueuedRecording: mocks.remove,
}));
vi.mock("@/lib/sync-coordinator", () => ({
  isSyncInProgress: mocks.busy,
  triggerSyncImmediate: mocks.sync,
}));
vi.mock("@/features/recordings/data/sync-service", () => ({ startSync: vi.fn() }));
vi.mock("@/features/recordings/views", () => ({
  AudioRecordingCard: ({
    primaryAction,
    statusLabel,
  }: {
    primaryAction: ReactNode;
    statusLabel: string;
  }) => (
    <div>
      {statusLabel}
      {primaryAction}
    </div>
  ),
}));
vi.mock("@/components/ui/motion-list", () => ({
  MotionList: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  MotionListItem: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
}));
vi.mock("@/hooks/useMobile", () => ({ useIsMobile: () => false }));
vi.mock("@/features/teams", () => ({ getTeamsAccessRequestUrl: vi.fn() }));
vi.mock("sonner", () => ({
  toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() },
}));

function show(status: QueuedRecording["status"] = "failed") {
  const recording: QueuedRecording = {
    id: "retained-source",
    blob: new Blob(["synthetic"]),
    status,
    retryCount: 5,
    createdAt: 1,
    metadata: {
      categoryId: "category",
      subcategoryId: "template",
      timestamp: 1,
    },
  };
  render(
    <AudioRecordingsList
      entries={[queuedFileEntry(recording)]}
      isLoading={false}
      viewMode="card"
      onViewDetails={vi.fn()}
      onPlay={vi.fn()}
      onDownload={vi.fn()}
      onShare={vi.fn()}
      onDelete={vi.fn()}
    />,
  );
}

describe("queued recording recovery actions", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.busy.mockReturnValue(false);
    mocks.sync.mockResolvedValue({ success: 0, failed: 1 });
  });
  it("shows the failed source and manually retries that source", async () => {
    show();
    expect(screen.getByText("Upload failed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry upload" }));
    await waitFor(() => expect(mocks.sync).toHaveBeenCalledOnce());
    expect(mocks.retry).toHaveBeenCalledWith("retained-source");
    expect(mocks.remove).not.toHaveBeenCalled();
  });
  it("removes the selected source without triggering an upload", async () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await screen.findByText("Removed");
    expect(mocks.remove).toHaveBeenCalledWith("retained-source");
    expect(mocks.sync).not.toHaveBeenCalled();
  });
  it("disables recovery actions during an active transfer", () => {
    show("uploading");
    expect(screen.getByRole("button", { name: "Remove" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Retry upload" })).toBeDisabled();
  });
});
