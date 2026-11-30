import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { startSync } from './sync-service';
import type { QueuedRecording } from '@/lib/pwa-queue';
import type { UploadedBlobCompletion } from '@/lib/upload-completion-receipt';
import { ApiError } from '@/lib/errors/ApiError';

const mocks = vi.hoisted(() => ({
  user: 'account-1', row: undefined as QueuedRecording | undefined, generation: 0,
  upload: vi.fn(), complete: vi.fn(), remove: vi.fn(), failed: vi.fn(), persist: vi.fn(),
}));
vi.mock('@/lib/offline-template-store', () => ({ getRememberedUser: () => mocks.user ? { user_id: mocks.user } : null }));
vi.mock('@/lib/online-status', () => ({ isOnline: () => Promise.resolve(true) }));
vi.mock('@/lib/upload-sync-lock', () => ({
  withUploadSyncLock: (_account: string, work: (lock: unknown) => unknown) => work({
    owner: `lease-${++mocks.generation}`, signal: new AbortController().signal, assertOwned: () => Promise.resolve(),
  }),
}));
vi.mock('./api', () => ({ uploadFile: mocks.upload }));
vi.mock('./upload-completion', () => ({ completeUploadedFile: mocks.complete }));
vi.mock('@/lib/telemetry', () => ({ exposeFeature: vi.fn(), featureEvent: vi.fn() }));
vi.mock('@/lib/pwa-queue', () => ({
  getPendingRecordings: () => Promise.resolve(mocks.row ? [{ ...mocks.row, metadata: structuredClone(mocks.row.metadata) }] : []),
  getQueuedCount: () => Promise.resolve(mocks.row ? 1 : 0),
  getQueuedRecording: () => Promise.resolve(mocks.row && { ...mocks.row }),
  markRecordingUploading: (_id: string, owner: { owner: string }) => {
    if (mocks.row) Object.assign(mocks.row, { status: 'uploading', uploadOwner: owner.owner });
    return Promise.resolve();
  },
  setRecordingCompletionReceipt: mocks.persist,
  markRecordingUploaded: mocks.remove,
  markRecordingFailed: mocks.failed,
  releaseRecordingUpload: () => {
    if (mocks.row?.status === 'uploading') Object.assign(mocks.row, { status: 'pending', uploadOwner: undefined });
    return Promise.resolve();
  },
}));

const receipt: UploadedBlobCompletion = { actionId: 'original-action', payload: {
  blob_url: 'https://storage.example.com/recordings/account-1/source.wav', filename: 'server-source.wav',
  prompt_category_id: 'category', prompt_subcategory_id: 'template',
  pre_session_form_data: { attendees: 'Jane Smith, EHCP' },
  recording_settings: { mime_type: 'audio/wav' },
} };

describe('queued completion replay', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.useFakeTimers();
    mocks.user = 'account-1';
    mocks.generation = 0;
    mocks.row = {
      id: 'original-queue', blob: new Blob(['WEBVTT'], { type: 'text/vtt' }), status: 'pending', retryCount: 0,
      createdAt: 1, metadata: { categoryId: 'category', subcategoryId: 'template', timestamp: 1, fileName: 'source.vtt' },
    };
    mocks.persist.mockImplementation((_id, saved) => {
      if (mocks.row) mocks.row.completionReceipt = structuredClone({ ...saved, accountId: 'account-1' });
      return Promise.resolve();
    });
    mocks.failed.mockImplementation((_id, error) => {
      if (mocks.row) Object.assign(mocks.row, { status: 'failed', retryCount: mocks.row.retryCount + 1, error });
      return Promise.resolve();
    });
    mocks.remove.mockImplementation(() => { mocks.row = undefined; return Promise.resolve(); });
  });
  afterEach(() => { vi.useRealTimers(); });

  it('recovers an accepted upload after response loss and a fresh sync owner without another upload', async () => {
    mocks.upload.mockImplementation(async (...args) => {
      await args[8].onBlobUploaded(receipt);
      throw new Error('Acceptance response lost');
    });
    expect(await startSync()).toMatchObject({ success: 0, failed: 1 });
    expect(mocks.row?.completionReceipt).toEqual({ ...receipt, accountId: 'account-1' });
    expect(mocks.remove).not.toHaveBeenCalled();

    mocks.complete.mockResolvedValue({ job_id: 'original-accepted-job' });
    const retry = startSync();
    await vi.runAllTimersAsync();
    expect(await retry).toMatchObject({ success: 1, failed: 0 });
    expect(mocks.upload).toHaveBeenCalledOnce();
    expect(mocks.complete).toHaveBeenCalledWith({ ...receipt, accountId: 'account-1' }, expect.any(AbortSignal));
    expect(mocks.remove).toHaveBeenCalledWith('original-queue', { accountId: 'account-1', owner: 'lease-2' });
    expect(mocks.row).toBeUndefined();
  });

  it('retains both receipt and source when the earlier source is missing, without creating another upload', async () => {
    mocks.row!.completionReceipt = { ...receipt, accountId: 'account-1' };
    mocks.complete.mockRejectedValue(new ApiError('Not found', { status: 404 }));
    expect(await startSync()).toMatchObject({ success: 0, failed: 1 });
    expect(await startSync()).toMatchObject({ success: 0, failed: 1 });
    expect(mocks.row?.completionReceipt?.payload.blob_url).toBe(receipt.payload.blob_url);
    expect(mocks.row?.blob.size).toBe(6);
    expect(mocks.row?.error).toContain('Unable to confirm the earlier upload');
    expect(mocks.upload).not.toHaveBeenCalled();
    expect(mocks.remove).not.toHaveBeenCalled();
  });

  it('does not replay a receipt recorded for another account', async () => {
    mocks.row!.completionReceipt = { ...receipt, accountId: 'account-2' };
    expect(await startSync()).toMatchObject({ success: 0, failed: 1 });
    expect(mocks.complete).not.toHaveBeenCalled();
    expect(mocks.upload).not.toHaveBeenCalled();
    expect(mocks.remove).not.toHaveBeenCalled();
  });

  it('does not remove the original source or receipt when sign-out cancels a replay', async () => {
    mocks.row!.completionReceipt = { ...receipt, accountId: 'account-1' };
    mocks.complete.mockImplementation(() => {
      mocks.user = 'account-2';
      window.dispatchEvent(new Event('sonic:auth-session-cleared'));
      return Promise.reject(new DOMException('Cancelled', 'AbortError'));
    });
    expect(await startSync()).toMatchObject({ success: 0, failed: 0 });
    expect(mocks.row?.completionReceipt?.accountId).toBe('account-1');
    expect(mocks.remove).not.toHaveBeenCalled();
    expect(mocks.failed).not.toHaveBeenCalled();
  });

  it('keeps a replay queued until a real job identity is confirmed', async () => {
    mocks.row!.completionReceipt = { ...receipt, accountId: 'account-1' };
    mocks.complete.mockResolvedValue({ queued: true, job_id: 'queued-copy' });
    expect(await startSync()).toMatchObject({ success: 0, failed: 1 });
    expect(mocks.row?.completionReceipt).toBeDefined();
    expect(mocks.upload).not.toHaveBeenCalled();
    expect(mocks.remove).not.toHaveBeenCalled();
  });
});
