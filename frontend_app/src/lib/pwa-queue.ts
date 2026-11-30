/**
 * PWA Upload Queue Storage Utility
 * 
 * Provides persistent storage for recordings queued for upload when offline.
 * Uses IndexedDB with idb library for type-safe operations.
 * Separate from draft-storage.ts - this is for upload retry queue only.
 */

import { openDB, unwrap } from 'idb';
import { getStorageLimits } from './audio-compression';
import { recordingDatabaseName } from './recording-storage-scope';
import { getRememberedUser } from './offline-template-store';
import { migrateLegacyRecordings } from './recording-storage-migration';
import { validateUploadCompletion } from './upload-completion-receipt';
import type { DBSchema, IDBPDatabase } from 'idb';
import type { AudioUploadMetadata } from '@/types/audio-upload';
import type { QueuedUploadCompletion, UploadedBlobCompletion } from './upload-completion-receipt';
import { featureEvent, newActionId } from "@/lib/telemetry";

const DB_NAME = 'SonicBriefUploadQueue';
const DB_VERSION = 1;
const STORE_NAME = 'pending-uploads';
const MAX_RETRY_COUNT = 5;

// Size-based timeout calculation constants
const BASE_UPLOAD_TIMEOUT = 20 * 60 * 1000; // 20 minutes base timeout
const MIN_UPLOAD_SPEED_BPS = 100 * 1024; // 100 KB/s (slow 3G assumption)

export interface QueuedRecording {
  id: string;
  blob: Blob;
  metadata: {
    categoryId: string;
    subcategoryId: string;
    categoryName?: string;
    subcategoryName?: string;
    preSessionData?: Record<string, any>;
    timestamp: number;
    fileName?: string;
    uploadMetadata?: AudioUploadMetadata;
  };
  status: 'pending' | 'uploading' | 'failed';
  retryCount: number;
  createdAt: number;
  lastAttempt?: number;
  error?: string;
  uploadOwner?: string;
  completionReceipt?: QueuedUploadCompletion;
}

interface UploadQueueDB extends DBSchema {
  [STORE_NAME]: {
    key: string;
    value: QueuedRecording;
    indexes: { 'by-status': string; 'by-created': number };
  };
}

/**
 * Calculate upload timeout based on file size
 * Uses worst-case upload speed assumption (100 KB/s on slow 3G)
 * to prevent false positives for "stuck" uploads on slow connections
 * 
 * @param fileSizeBytes - Size of the file in bytes
 * @returns Timeout in milliseconds
 */
export function calculateUploadTimeout(fileSizeBytes: number): number {
  if (fileSizeBytes <= 0) {
    return BASE_UPLOAD_TIMEOUT;
  }
  
  // Calculate estimated upload time at minimum speed
  const estimatedTimeSeconds = fileSizeBytes / MIN_UPLOAD_SPEED_BPS;
  const estimatedTimeMs = estimatedTimeSeconds * 1000;
  
  // Return the maximum of base timeout or estimated time
  return Math.max(BASE_UPLOAD_TIMEOUT, estimatedTimeMs);
}

/**
 * Initialize and get database instance
 */
async function getDB(accountId?: string): Promise<IDBPDatabase<UploadQueueDB>> {
  const scopedDb = await openDB<UploadQueueDB>(accountId ? `${DB_NAME}:${encodeURIComponent(accountId)}` : recordingDatabaseName(DB_NAME), DB_VERSION, {
    upgrade(db) {
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        const store = db.createObjectStore(STORE_NAME, { keyPath: 'id' });
        store.createIndex('by-status', 'status');
        store.createIndex('by-created', 'createdAt');
      }
    },
  });
  // Cleanup from a signed-out upload must use its existing DB without migrating another session.
  if (accountId && getRememberedUser()?.user_id !== accountId) return scopedDb;
  try {
    await migrateLegacyRecordings(DB_NAME, STORE_NAME, unwrap(scopedDb));
    return scopedDb;
  } catch (error) {
    scopedDb.close();
    throw error;
  }
}

/**
 * Add a recording to the upload queue
 * Stores the original upload without compression for offline sync.
 * Audio conversion happens during sync when back online.
 */
export async function queueRecording(
  blob: Blob,
  metadata: QueuedRecording['metadata']
): Promise<string> {
  const db = await getDB();
  
  const queuedBlob = blob;
  
  console.debug('[pwa-queue] Queueing recording without compression', {
    type: blob.type,
    sizeMB: (blob.size / (1024 * 1024)).toFixed(2)
  });
  
  // Check individual file size against platform limits
  const limits = getStorageLimits();
  const fileSizeMB = queuedBlob.size / (1024 * 1024);
  
 if (fileSizeMB > limits.singleFileMB) {
    throw new Error(
      `Unable to queue recording. Please ensure you are connected to a strong internet connection before pressing Submit. ` +
      `File size: ${fileSizeMB.toFixed(1)}MB exceeds limit of ${limits.singleFileMB}MB.`
    );
  }

  // Check total queue size
  const allRecordings = await db.getAll(STORE_NAME);
  const totalQueueSizeMB = allRecordings.reduce((sum, r) => sum + (r.blob.size / (1024 * 1024)), 0);
  
  if (totalQueueSizeMB + fileSizeMB > limits.totalQueueMB) {
    throw new Error(
      `Queue full on ${limits.platform}: Total would be ${(totalQueueSizeMB + fileSizeMB).toFixed(1)}MB, ` +
      `limit is ${limits.totalQueueMB}MB. Please upload queued recordings to free space.`
    );
  }
  
  const id = `queued-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
  
  const recording: QueuedRecording = {
    id,
    blob: queuedBlob,
    metadata: { ...metadata, uploadMetadata: { ...metadata.uploadMetadata, activity_action_id: metadata.uploadMetadata?.activity_action_id ?? newActionId() } },
    status: 'pending',
    retryCount: 0,
    createdAt: Date.now(),
  };

  await db.add(STORE_NAME, recording);
  
  featureEvent("offline_queue", "succeeded", { milestone: "queued", template_id: metadata.subcategoryId }, recording.metadata.uploadMetadata?.activity_action_id);
  return id;
}

/**
 * Get all pending recordings from the queue
 * Uploading items are visible only to the account lock holder recovering interrupted work.
 */
export async function getPendingRecordings(recoverInterrupted = false, accountId?: string): Promise<Array<QueuedRecording>> {
  const db = await getDB(accountId);
  const recordings = await db.getAllFromIndex(STORE_NAME, 'by-status', 'pending');
  const failed = await db.getAllFromIndex(STORE_NAME, 'by-status', 'failed');
  const retryable = failed.filter(r => r.retryCount < MAX_RETRY_COUNT);
  // Only the account lock holder may reclaim an interrupted upload. Queue reads never change its state.
  const interrupted = recoverInterrupted
    ? await db.getAllFromIndex(STORE_NAME, 'by-status', 'uploading') : [];
  return [...recordings, ...retryable, ...interrupted].sort((a, b) => a.createdAt - b.createdAt);
}

/**
 * Get count of pending recordings
 */
export async function getQueuedCount(): Promise<number> {
  const db = await getDB();
  const pending = await db.countFromIndex(STORE_NAME, 'by-status', 'pending');
  
  // Count failed that can still be retried
  const failed = await db.getAllFromIndex(STORE_NAME, 'by-status', 'failed');
  const retryable = failed.filter(r => r.retryCount < MAX_RETRY_COUNT).length;
  
  // Include interrupted uploads so a later lock holder can recover after a tab closes.
  const uploading = await db.countFromIndex(STORE_NAME, 'by-status', 'uploading');
  return pending + retryable + uploading;
}

/**
 * Mark recording as successfully uploaded and remove from queue
 */
export interface QueueUploadOwner { accountId: string; owner: string }

/** A completion POST is safe only after its exact source identity is durable. */
export async function setRecordingCompletionReceipt(
  id: string,
  receipt: UploadedBlobCompletion,
  ownership: QueueUploadOwner,
): Promise<void> {
  validateUploadCompletion(receipt);
  if (getRememberedUser()?.user_id !== ownership.accountId) {
    throw new Error('The upload account changed before completion could be saved.');
  }
  const db = await getDB(ownership.accountId);
  const tx = db.transaction(STORE_NAME, 'readwrite');
  const recording = await tx.store.get(id);
  if (getRememberedUser()?.user_id !== ownership.accountId ||
      !recording || recording.status !== 'uploading' || recording.uploadOwner !== ownership.owner) {
    throw new Error('Upload ownership changed before completion could be saved.');
  }
  await tx.store.put({ ...recording, completionReceipt: { ...receipt, accountId: ownership.accountId } });
  await tx.done;
}

/** Bind sync writes to the original account and fence stale upload attempts. */
async function updateOwnedRecording(
  id: string,
  ownership: QueueUploadOwner | undefined,
  update: (recording: QueuedRecording) => QueuedRecording | null,
  claimFrom?: { owner?: string },
): Promise<void> {
  const db = await getDB(ownership?.accountId);
  const tx = db.transaction(STORE_NAME, 'readwrite');
  const recording = await tx.store.get(id);
  if (recording && (!ownership || (claimFrom ? recording.uploadOwner === claimFrom.owner : recording.uploadOwner === ownership.owner))) {
    const updated = update(recording);
    if (updated) await tx.store.put(updated);
    else await tx.store.delete(id);
  }
  await tx.done;
}

export async function markRecordingUploaded(id: string, ownership?: QueueUploadOwner): Promise<void> {
  await updateOwnedRecording(id, ownership, () => null);
}

export async function markRecordingFailed(id: string, error: string, ownership?: QueueUploadOwner): Promise<void> {
  await updateOwnedRecording(id, ownership, recording => ({
    ...recording, status: 'failed', retryCount: recording.retryCount + 1,
    lastAttempt: Date.now(), error,
  }));
}

export async function releaseRecordingUpload(id: string, ownership: QueueUploadOwner): Promise<void> {
  await updateOwnedRecording(id, ownership, recording => recording.status === 'uploading'
    ? { ...recording, status: 'pending', uploadOwner: undefined } : recording);
}

export async function markRecordingUploading(id: string, ownership?: QueueUploadOwner, previousOwner?: string): Promise<void> {
  await updateOwnedRecording(id, ownership, recording => ({
    ...recording, status: 'uploading', lastAttempt: Date.now(), uploadOwner: ownership?.owner,
  }), { owner: previousOwner });
}

/**
 * Get a specific recording from the queue
 */
export async function getQueuedRecording(id: string): Promise<QueuedRecording | undefined> {
  const db = await getDB();
  return await db.get(STORE_NAME, id);
}

/** Failed uploads remain stored until explicitly removed or successfully uploaded. */
export async function clearCompletedRecordings(): Promise<void> {
  // Retained for existing callers; retry exhaustion is not completion.
}

/** All retained uploads, including active and exhausted attempts, for display. */
export async function getQueuedRecordings(): Promise<Array<QueuedRecording>> {
  const db = await getDB();
  return (await db.getAll(STORE_NAME)).sort((a, b) => a.createdAt - b.createdAt);
}

export async function getRetainedRecordingCount(): Promise<number> {
  const db = await getDB();
  return db.count(STORE_NAME);
}

/** A manual retry starts another bounded retry cycle without changing the source. */
export async function retryFailedRecordings(recordingId?: string): Promise<void> {
  const db = await getDB();
  const transaction = db.transaction(STORE_NAME, 'readwrite');
  const failed = await transaction.store.index('by-status').getAll('failed');
  for (const recording of failed) {
    if (recordingId && recording.id !== recordingId) continue;
    await transaction.store.put({ ...recording, status: 'pending', retryCount: 0, error: undefined });
  }
  await transaction.done;
}

export async function removeQueuedRecording(id: string): Promise<void> {
  const db = await getDB();
  const transaction = db.transaction(STORE_NAME, 'readwrite');
  const recording = await transaction.store.get(id);
  if (recording?.status === 'uploading') throw new Error('Wait for the upload to finish before removing this recording.');
  await transaction.store.delete(id);
  await transaction.done;
}

/**
 * Clear all recordings from queue (for debugging/testing)
 */
export async function clearAllQueue(): Promise<void> {
  const db = await getDB();
  await db.clear(STORE_NAME);
  console.debug('[pwa-queue] Queue cleared');
}

/**
 * Get queue statistics
 */
export async function getQueueStats(): Promise<{
  pending: number;
  failed: number;
  retryable: number;
  totalSize: number;
}> {
  const db = await getDB();
  const all = await db.getAll(STORE_NAME);
  
  const pending = all.filter(r => r.status === 'pending').length;
  const failed = all.filter(r => r.status === 'failed').length;
  const retryable = all.filter(r => r.status === 'failed' && r.retryCount < MAX_RETRY_COUNT).length;
  const totalSize = all.reduce((sum, r) => sum + r.blob.size, 0);
  
  return { pending, failed, retryable, totalSize };
}
