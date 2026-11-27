import type { UploadedBlobCompletion } from '@/lib/upload-completion-receipt';
import type { UploadResponse } from '@/types/api';
import { UPLOAD_COMPLETE_API } from '@/shared/api/constants';
import { httpClient } from '@/shared/api/client/httpClient';
import { validateUploadCompletion } from '@/lib/upload-completion-receipt';

export { validateUploadCompletion } from '@/lib/upload-completion-receipt';
export type { UploadCompletionPayload, UploadedBlobCompletion } from '@/lib/upload-completion-receipt';

/** Replaying this request recovers the existing owner/source job on the backend. */
export async function completeUploadedFile(
  receipt: UploadedBlobCompletion,
  signal?: AbortSignal,
): Promise<UploadResponse> {
  validateUploadCompletion(receipt);
  signal?.throwIfAborted();
  const response = await httpClient.post(UPLOAD_COMPLETE_API, receipt.payload, {
    signal, headers: { 'X-Activity-ID': receipt.actionId },
  });
  signal?.throwIfAborted();
  const raw = response.data;
  const jobId = raw?.job_id || raw?.id;
  if (raw?.queued || typeof jobId !== 'string' || !jobId) {
    throw new Error('Upload has not been confirmed. The recording remains queued.');
  }
  return { ...raw, job_id: jobId } as UploadResponse;
}
