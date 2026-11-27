import { beforeEach, describe, expect, it, vi } from "vitest";
import type { QueuedRecording } from "@/lib/pwa-queue";
import {
  clearCompletedRecordings,
  getPendingRecordings,
  getQueuedCount,
  getQueuedRecordings,
  getRetainedRecordingCount,
  removeQueuedRecording,
  retryFailedRecordings,
} from "@/lib/pwa-queue";

const mocks = vi.hoisted(() => ({ rows: new Map<string, QueuedRecording>() }));
vi.mock("idb", () => {
  const store = {
    get: async (id: string) => structuredClone(mocks.rows.get(id)),
    put: async (row: QueuedRecording) => {
      mocks.rows.set(row.id, structuredClone(row));
    },
    delete: async (id: string) => {
      mocks.rows.delete(id);
    },
    index: () => ({
      getAll: async (status: string) =>
        [...mocks.rows.values()]
          .filter((row) => row.status === status)
          .map((row) => structuredClone(row)),
    }),
  };
  const db = {
    getAll: async () =>
      [...mocks.rows.values()].map((row) => structuredClone(row)),
    count: async () => mocks.rows.size,
    getAllFromIndex: async (_store: string, _index: string, status: string) =>
      store.index().getAll(status),
    countFromIndex: async (_store: string, _index: string, status: string) =>
      (await store.index().getAll(status)).length,
    put: async (_store: string, row: QueuedRecording) => store.put(row),
    transaction: () => ({ store, done: Promise.resolve() }),
  };
  return { openDB: async () => db, unwrap: (value: unknown) => value };
});
vi.mock("@/lib/recording-storage-scope", () => ({
  recordingDatabaseName: () => "test-queue",
}));
vi.mock("@/lib/recording-storage-migration", () => ({
  migrateLegacyRecordings: vi.fn(),
}));
vi.mock("@/lib/audio-compression", () => ({ getStorageLimits: vi.fn() }));
vi.mock("@/lib/telemetry", () => ({
  featureEvent: vi.fn(),
  newActionId: vi.fn(),
}));

function add(id: string, status: QueuedRecording["status"], retryCount = 0) {
  mocks.rows.set(id, {
    id,
    status,
    retryCount,
    blob: new Blob(["synthetic audio"]),
    metadata: {
      categoryId: "category",
      subcategoryId: "template",
      timestamp: 1,
    },
    createdAt: Date.now(),
    lastAttempt: Date.now(),
  });
}

describe("retained upload recovery", () => {
  beforeEach(() => {
    mocks.rows.clear();
  });

  it("retains every source and counts interrupted uploads for locked recovery while pending reads exclude them", async () => {
    add("pending", "pending");
    add("exhausted", "failed", 5);
    add("active", "uploading");
    add("retryable", "failed", 4);
    expect((await getQueuedRecordings()).map((row) => row.id)).toEqual([
      "pending",
      "exhausted",
      "active",
      "retryable",
    ]);
    expect(await getRetainedRecordingCount()).toBe(4);
    expect((await getPendingRecordings()).map((row) => row.id)).toEqual([
      "pending",
      "retryable",
    ]);
    expect(await getQueuedCount()).toBe(3);
    const recoverable = (await getPendingRecordings(true)).map(row => row.id);
    expect(recoverable).toEqual(expect.arrayContaining(["pending", "retryable", "active"]));
    expect(recoverable).not.toContain("exhausted");
  });

  it("retains exhausted audio through cleanup and re-enables it only on manual retry", async () => {
    add("exhausted", "failed", 5);
    add("active", "uploading");
    const originalBlob = mocks.rows.get("exhausted")?.blob;
    await clearCompletedRecordings();
    expect(mocks.rows.get("exhausted")?.blob).toBe(originalBlob);
    await retryFailedRecordings();
    expect(mocks.rows.get("exhausted")).toMatchObject({
      status: "pending",
      retryCount: 0,
    });
    expect(mocks.rows.get("active")?.status).toBe("uploading");
    expect((await getPendingRecordings()).map(row => row.id)).toEqual(["exhausted"]);
    expect(await getQueuedCount()).toBe(2);
  });

  it("explicit removal deletes the source so it cannot upload again", async () => {
    add("failed", "failed", 1);
    await removeQueuedRecording("failed");
    expect(await getRetainedRecordingCount()).toBe(0);
    expect(await getPendingRecordings()).toEqual([]);
  });

  it("refuses removal of an active transfer", async () => {
    add("active", "uploading");
    await expect(removeQueuedRecording("active")).rejects.toThrow(
      "Wait for the upload",
    );
    expect(mocks.rows.has("active")).toBe(true);
  });
});
