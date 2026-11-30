import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { UploadedBlobCompletion } from '@/features/recordings/data/upload-completion';
import { uploadFile } from '@/features/recordings/data/api';
import { completeUploadedFile } from '@/features/recordings/data/upload-completion';
import { ApiError } from '@/lib/errors/ApiError';
import { UPLOAD_COMPLETE_API, UPLOAD_REQUEST_TOKEN_API } from '@/shared/api/constants';

const mocks = vi.hoisted(() => ({ post: vi.fn(), upload: vi.fn(), remove: vi.fn(), queue: vi.fn() }));
vi.mock('@azure/storage-blob', () => ({ BlockBlobClient: class {
  uploadData = mocks.upload;
  deleteIfExists = mocks.remove;
} }));
vi.mock('@/shared/api/client/httpClient', () => ({ httpClient: { post: mocks.post }, directBackendClient: { post: mocks.post } }));
vi.mock('@/lib/pwa-queue', () => ({ queueRecording: mocks.queue }));
vi.mock('@/lib/telemetry', () => ({ exposeFeature: vi.fn(), captureException: vi.fn(), featureEvent: () => 'action-id' }));

const source = 'https://storage.example.com/recordings/account-1/source.wav';
const token = { data: { sas_url: `${source}?sig=secret`, blob_url: source, filename: 'server-name.wav' } };
const file = () => new File(['audio'], 'local.wav', { type: 'audio/wav' });

describe('durable queued upload completion', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.upload.mockResolvedValue(undefined);
  });

  it('persists exact completion before POST and replays it after a lost acceptance response', async () => {
    let persisted!: UploadedBlobCompletion;
    const order: Array<string> = [];
    mocks.post.mockResolvedValueOnce(token).mockImplementationOnce(() => {
      order.push('complete');
      throw new Error('Acceptance response lost');
    });
    const metadata = {
      audio_duration_seconds: 12,
      recording_settings: { mime_type: 'audio/wav' },
      recording_consent: { accepted: true as const, accepted_at: '2026-11-05T14:00:00Z', policy_version: '1' },
    };
    await expect(uploadFile(file(), 'category', 'template', { subject: 'meeting' }, undefined, metadata, undefined, undefined, {
      queueWhenOffline: false,
      onBlobUploaded: (receipt) => {
        order.push('persist');
        persisted = JSON.parse(JSON.stringify(receipt));
        return Promise.resolve();
      },
    })).rejects.toThrow('Acceptance response lost');
    expect(order).toEqual(['persist', 'complete']);
    expect(persisted.payload).toMatchObject({
      blob_url: source, filename: 'server-name.wav', prompt_category_id: 'category',
      prompt_subcategory_id: 'template', pre_session_form_data: { subject: 'meeting' }, ...metadata,
    });
    expect(JSON.stringify(persisted)).not.toContain('sig=');

    // A fresh sync can reconstruct this request solely from the saved receipt.
    mocks.post.mockResolvedValueOnce({ data: { id: 'same-accepted-job', status: 'uploaded' } });
    await expect(completeUploadedFile(JSON.parse(JSON.stringify(persisted)))).resolves.toMatchObject({ job_id: 'same-accepted-job' });
    expect(mocks.post.mock.calls.filter(([url]) => url === UPLOAD_REQUEST_TOKEN_API)).toHaveLength(1);
    expect(mocks.post.mock.calls.filter(([url]) => url === UPLOAD_COMPLETE_API).map(([, payload]) => payload)).toEqual([persisted.payload, persisted.payload]);
    expect(mocks.upload).toHaveBeenCalledOnce();
    expect(mocks.remove).not.toHaveBeenCalled();
    expect(mocks.queue).not.toHaveBeenCalled();
  });

  it('does not send completion if receipt persistence fails', async () => {
    mocks.post.mockResolvedValueOnce(token);
    await expect(uploadFile(file(), 'category', 'template', undefined, undefined, undefined, undefined, undefined, {
      queueWhenOffline: false,
      onBlobUploaded: () => Promise.reject(new Error('Storage unavailable')),
    })).rejects.toThrow('Storage unavailable');
    expect(mocks.post).toHaveBeenCalledOnce();
    expect(mocks.remove).not.toHaveBeenCalled();
    expect(mocks.queue).not.toHaveBeenCalled();
  });

  it('retains the committed source and receipt when cancellation follows acceptance', async () => {
    const controller = new AbortController();
    let persisted!: UploadedBlobCompletion;
    mocks.post.mockResolvedValueOnce(token).mockImplementationOnce(() => {
      controller.abort();
      return Promise.reject(new DOMException('Response cancelled', 'AbortError'));
    });
    await expect(uploadFile(file(), 'category', 'template', undefined, undefined, undefined, controller.signal, undefined, {
      queueWhenOffline: false,
      onBlobUploaded: (receipt) => { persisted = receipt; return Promise.resolve(); },
    })).rejects.toMatchObject({ name: 'UploadCancelledError' });
    expect(persisted.payload.blob_url).toBe(source);
    expect(mocks.remove).not.toHaveBeenCalled();
    mocks.post.mockResolvedValueOnce({ data: { job_id: 'accepted' } });
    await expect(completeUploadedFile(persisted)).resolves.toMatchObject({ job_id: 'accepted' });
    expect(mocks.upload).toHaveBeenCalledOnce();
  });

  it('keeps the persisted completion reference when cancellation happens before its POST', async () => {
    const controller = new AbortController();
    let persisted!: UploadedBlobCompletion;
    mocks.post.mockResolvedValueOnce(token);
    await expect(uploadFile(file(), 'category', 'template', undefined, undefined, undefined, controller.signal, undefined, {
      queueWhenOffline: false,
      onBlobUploaded: (receipt) => {
        persisted = receipt;
        controller.abort();
        return Promise.resolve();
      },
    })).rejects.toMatchObject({ name: 'UploadCancelledError' });
    expect(persisted.payload.blob_url).toBe(source);
    expect(mocks.post).toHaveBeenCalledOnce();
    expect(mocks.remove).not.toHaveBeenCalled();
  });

  it('retains the queued source when direct upload is unavailable without multipart fallback', async () => {
    mocks.post.mockRejectedValueOnce(new ApiError('Not found', { status: 404 }));
    await expect(uploadFile(file(), 'category', 'template', undefined, undefined, undefined, undefined, undefined, {
      queueWhenOffline: false, onBlobUploaded: () => Promise.resolve(),
    })).rejects.toBeInstanceOf(Error);
    expect(mocks.post).toHaveBeenCalledOnce();
    expect(mocks.upload).not.toHaveBeenCalled();
    expect(mocks.queue).not.toHaveBeenCalled();
  });

  it('propagates a missing earlier upload without requesting another source', async () => {
    const receipt: UploadedBlobCompletion = { payload: { blob_url: source, filename: 'source.wav', prompt_category_id: 'category', prompt_subcategory_id: 'template' } };
    const error = new ApiError('Not found', { status: 404 });
    mocks.post.mockRejectedValue(error);
    await expect(completeUploadedFile(receipt)).rejects.toBe(error);
    expect(mocks.post.mock.calls[0][0]).toBe(UPLOAD_COMPLETE_API);
    expect(mocks.upload).not.toHaveBeenCalled();
  });
});
