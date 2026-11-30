import { beforeEach, describe, expect, it, vi } from "vitest";
import { startSync } from "./sync-service";

vi.mock('@/lib/upload-sync-lock', () => ({ withUploadSyncLock: (_account: string, work: (lock: unknown) => unknown) => work({ owner: 'test-owner', signal: new AbortController().signal, assertOwned: async () => {} }) }));

const mocks = vi.hoisted(() => ({
  pending: vi.fn(),
  online: vi.fn(),
  user: vi.fn(),
  upload: vi.fn(),
  remove: vi.fn(),
  failed: vi.fn(),
  uploading: vi.fn(),
  release: vi.fn(),
}));
vi.mock("@/lib/offline-template-store", () => ({ getRememberedUser: mocks.user }));
vi.mock("@/lib/online-status", () => ({ isOnline: mocks.online }));
vi.mock("@/lib/pwa-queue", () => ({
  getPendingRecordings: mocks.pending,
  getQueuedCount: vi.fn(),
  getQueuedRecording: () => Promise.resolve({ status: "uploading", uploadOwner: "test-owner" }),
  releaseRecordingUpload: mocks.release,
  markRecordingUploading: mocks.uploading,
  markRecordingUploaded: mocks.remove,
  markRecordingFailed: mocks.failed,
}));
vi.mock("./api", () => ({ uploadFile: mocks.upload }));
vi.mock("@/lib/telemetry", () => ({
  exposeFeature: vi.fn(),
  featureEvent: vi.fn(),
}));

describe("queue sync recovery", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.user.mockReturnValue({ user_id: "account-1" });
    mocks.online.mockResolvedValue(true);
    mocks.pending.mockResolvedValue([
      {
        id: "retained-source",
        blob: new Blob(["WEBVTT"], { type: "text/vtt" }),
        metadata: {
          categoryId: "category",
          subcategoryId: "template",
          timestamp: 1,
          fileName: "meeting.vtt",
        },
      },
    ]);
  });

  it("does no connectivity or queue work signed out", async () => {
    mocks.user.mockReturnValue(null);
    expect((await startSync()).total).toBe(0);
    expect(mocks.online).not.toHaveBeenCalled();
    expect(mocks.pending).not.toHaveBeenCalled();
  });

  it("stops if identity changes while reading the queue", async () => {
    mocks.pending.mockImplementation(async () => {
      mocks.user.mockReturnValue({ user_id: "account-2" });
      return [{ id: "old-source" }];
    });
    expect((await startSync()).total).toBe(0);
    expect(mocks.uploading).not.toHaveBeenCalled();
    expect(mocks.upload).not.toHaveBeenCalled();
  });

  it("keeps the original source and reports failure if the upload is merely queued", async () => {
    mocks.upload.mockResolvedValue({ queued: true, job_id: "queued-copy" });
    const result = await startSync();
    expect(result).toMatchObject({ success: 0, failed: 1 });
    expect(mocks.remove).not.toHaveBeenCalled();
    expect(mocks.failed).toHaveBeenCalledWith(
      "retained-source",
      expect.any(String),
      { accountId: "account-1", owner: "test-owner" },
    );
    expect(mocks.upload.mock.calls[0][8]).toEqual({ queueWhenOffline: false, onBlobUploaded: expect.any(Function) });
  });

  it("keeps the original source after transport failure", async () => {
    mocks.upload.mockRejectedValue(new Error("Connection lost"));
    expect(await startSync()).toMatchObject({ success: 0, failed: 1 });
    expect(mocks.remove).not.toHaveBeenCalled();
  });

  it("does not remove a source under a different account after upload resolves", async () => {
    mocks.upload.mockImplementation(async () => {
      mocks.user.mockReturnValue({ user_id: "account-2" });
      return { job_id: "job-1" };
    });
    expect((await startSync()).success).toBe(0);
    expect(mocks.remove).not.toHaveBeenCalled();
    expect(mocks.failed).not.toHaveBeenCalled();
    expect(mocks.release).toHaveBeenCalledWith("retained-source", { accountId: "account-1", owner: "test-owner" });
  });
});
