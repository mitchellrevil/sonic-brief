import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { UploadedBlobCompletion } from '@/features/recordings/data/upload-completion';
import type { QueuedRecording } from '@/lib/pwa-queue';
import { getQueuedRecording, markRecordingUploaded, setRecordingCompletionReceipt } from '@/lib/pwa-queue';

const mocks = vi.hoisted(() => ({ user: 'owner', databases: new Map<string, Map<string, QueuedRecording>>() }));
vi.mock('idb', () => ({
  unwrap: (value: unknown) => value,
  openDB: (name: string) => {
    let rows = mocks.databases.get(name);
    if (!rows) { rows = new Map(); mocks.databases.set(name, rows); }
    const savedRows = rows;
    // Node structuredClone cannot clone jsdom Blobs; real IndexedDB does.
    const copy = (row?: QueuedRecording) => row && { ...structuredClone({ ...row, blob: undefined }), blob: row.blob };
    const store = {
      get: (id: string) => Promise.resolve(copy(savedRows.get(id))),
      put: (row: QueuedRecording) => { savedRows.set(row.id, copy(row)!); return Promise.resolve(); },
      delete: (id: string) => { savedRows.delete(id); return Promise.resolve(); },
    };
    return Promise.resolve({
      get: (_store: string, id: string) => store.get(id),
      transaction: () => ({ store, done: Promise.resolve() }),
    });
  },
}));
vi.mock('@/lib/offline-template-store', () => ({ getRememberedUser: () => mocks.user ? { user_id: mocks.user } : null }));
vi.mock('@/lib/recording-storage-scope', () => ({ recordingDatabaseName: (prefix: string) => `${prefix}:${mocks.user}` }));
vi.mock('@/lib/recording-storage-migration', () => ({ migrateLegacyRecordings: vi.fn() }));
vi.mock('@/lib/audio-compression', () => ({ getStorageLimits: vi.fn() }));
vi.mock('@/lib/telemetry', () => ({ featureEvent: vi.fn(), newActionId: vi.fn() }));

const owner = { accountId: 'owner', owner: 'lease-1' };
const receipt: UploadedBlobCompletion = { actionId: 'action', payload: {
  blob_url: 'https://storage.example.com/recordings/owner/source.wav', filename: 'source.wav',
  prompt_category_id: 'category', prompt_subcategory_id: 'template',
} };

describe('owner-scoped persisted completion receipt', () => {
  beforeEach(() => {
    mocks.user = 'owner';
    mocks.databases.clear();
    mocks.databases.set('SonicBriefUploadQueue:owner', new Map([['recording', {
      id: 'recording', status: 'uploading', uploadOwner: 'lease-1', retryCount: 1,
      blob: new Blob(['original']), metadata: { categoryId: 'category', subcategoryId: 'template', timestamp: 1 }, createdAt: 1,
    }]]));
  });

  it('retains the exact receipt and original source through a fresh queue read', async () => {
    await setRecordingCompletionReceipt('recording', receipt, owner);
    const restored = await getQueuedRecording('recording');
    expect(restored?.completionReceipt).toEqual({ ...receipt, accountId: 'owner' });
    expect(restored?.blob.size).toBe(8);
    expect(restored?.status).toBe('uploading');
    expect(restored?.retryCount).toBe(1);
    await markRecordingUploaded('recording', owner);
    expect(await getQueuedRecording('recording')).toBeUndefined();
  });

  it('refuses a stale uploader instead of falsely acknowledging persistence', async () => {
    await expect(setRecordingCompletionReceipt('recording', receipt, { ...owner, owner: 'old-lease' })).rejects.toThrow();
    expect((await getQueuedRecording('recording'))?.completionReceipt).toBeUndefined();
  });

  it('never writes a receipt under another signed-in account', async () => {
    mocks.user = 'other-owner';
    await expect(setRecordingCompletionReceipt('recording', receipt, owner)).rejects.toThrow();
    expect(mocks.databases.has('SonicBriefUploadQueue:other-owner')).toBe(false);
    expect(mocks.databases.get('SonicBriefUploadQueue:owner')?.get('recording')?.completionReceipt).toBeUndefined();
  });

  it('refuses to claim receipt persistence when the queue record disappeared', async () => {
    mocks.databases.get('SonicBriefUploadQueue:owner')?.delete('recording');
    await expect(setRecordingCompletionReceipt('recording', receipt, owner)).rejects.toThrow();
  });

  it('refuses to persist a temporary SAS credential', async () => {
    await expect(setRecordingCompletionReceipt('recording', { ...receipt, payload: { ...receipt.payload, blob_url: `${receipt.payload.blob_url}?sig=secret` } }, owner)).rejects.toThrow();
    expect((await getQueuedRecording('recording'))?.completionReceipt).toBeUndefined();
  });
});
