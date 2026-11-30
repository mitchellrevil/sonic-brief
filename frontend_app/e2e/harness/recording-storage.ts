import { openDB } from "idb";

export { deleteDraftRecording, getAllDrafts, getDraftRecording, saveDraftRecording } from "../../src/lib/draft-storage";
export { getQueuedRecording, getQueuedCount, markRecordingUploaded } from "../../src/lib/pwa-queue";
export { migrateLegacyRecordings } from "../../src/lib/recording-storage-migration";

export function signIn(userId: string) {
  localStorage.setItem("sonic-offline-session-v1", JSON.stringify({
    user: { user_id: userId, email: `${userId}@example.test`, permission: "User" },
    savedAt: Date.now(),
  }));
}

export async function seed(name: string, store: string, recordings: Array<{ id: string; [key: string]: unknown }>) {
  const db = await openDB(name, 1, {
    upgrade(database) { database.createObjectStore(store, { keyPath: "id" }); },
  });
  const transaction = db.transaction(store, "readwrite");
  for (const recording of recordings) await transaction.store.put(recording);
  await transaction.done;
  db.close();
}

export async function rows(name: string, store: string) {
  const db = await openDB(name);
  try { return await db.getAll(store); }
  finally { db.close(); }
}

export function draft(id = "old-draft") {
  return {
    id, categoryId: "folder", subcategoryId: "template", categoryName: "Folder",
    subcategoryName: "Template", duration: 12, timestamp: Date.now(),
    audioBlob: new Blob(["legacy audio"], { type: "audio/webm" }),
    continuationBlob: new Blob(["continued audio"], { type: "audio/webm" }),
    recordingConsent: { accepted: true, policy_version: "recording-disclaimer-v1", accepted_at: "2026-10-28T10:00:00Z" },
  };
}

export function queued() {
  return {
    id: "old-upload", blob: new Blob(["queued audio"], { type: "audio/wav" }),
    status: "failed", retryCount: 2, createdAt: Date.now(),
    metadata: { categoryId: "folder", subcategoryId: "template", timestamp: Date.now() },
  };
}
