import type { AudioUploadMetadata } from '@/types/audio-upload';

export interface UploadCompletionPayload {
  blob_url: string;
  filename: string;
  prompt_category_id: string;
  prompt_subcategory_id: string;
  pre_session_form_data?: Record<string, unknown>;
  audio_duration_seconds?: number;
  audio_duration_minutes?: number;
  recording_settings?: AudioUploadMetadata['recording_settings'];
  recording_consent?: AudioUploadMetadata['recording_consent'];
  teams_event_id?: string;
}

/** Contains the exact completion request, never the temporary storage SAS. */
export interface UploadedBlobCompletion {
  payload: UploadCompletionPayload;
  actionId?: string;
}

export interface QueuedUploadCompletion extends UploadedBlobCompletion {
  accountId: string;
}

export function validateUploadCompletion(receipt: UploadedBlobCompletion): void {
  const url = new URL(receipt.payload.blob_url);
  if (!['http:', 'https:'].includes(url.protocol) || url.search || url.hash || url.username || url.password) {
    throw new Error('The upload completion reference must not contain temporary credentials.');
  }
}
