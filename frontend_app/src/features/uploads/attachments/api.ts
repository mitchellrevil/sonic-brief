import { getUploadDurationSeconds } from "../audio-duration";
import type { AttachmentJob, AttachmentMetadata } from "./types";
import { transferFileToBlob } from "@/features/recordings/data/renewable-blob-upload";
import { httpClient } from "@/shared/api/client/httpClient";
import { JOBS_API, UPLOAD_COMPLETE_API } from "@/shared/api/constants";


// Keep the existing wire contract while the UI uses attachments for all sources.
export const attachmentJobKey = (jobId: string) =>
  ["document-job", jobId] as const;

export async function getAttachmentJob(jobId: string): Promise<AttachmentJob> {
  const response = await httpClient.get<{ job: AttachmentJob }>(
    `${JOBS_API}/${jobId}`,
  );
  return response.data.job;
}

export async function createAttachmentJob(
  files: Array<File>,
  metadata: AttachmentMetadata,
) {
  const response = await httpClient.post<AttachmentJob>(
    JOBS_API.replace(/\/jobs$/, "/document-jobs"),
    {
      filenames: files.map((file) => file.name),
      file_sizes: files.map((file) => file.size),
      ...metadata,
    },
  );
  return response.data;
}

export async function uploadAttachment(
  jobId: string,
  attachmentId: string,
  file: File,
  {
    retry = false,
    onProgress,
  }: { retry?: boolean; onProgress: (percentage: number) => void },
) {
  const { blob_url, filename } = await transferFileToBlob(file, {
    actionId: crypto.randomUUID(),
    onProgress: (loaded) => onProgress(Math.floor(loaded / file.size * 100)),
  });
  const response = await httpClient.post<AttachmentJob>(
    UPLOAD_COMPLETE_API,
    {
      blob_url,
      // A cached backend requires a top-level filename for single-file submission.
      // Keeping it here prevents an older backend from starting a separate job.
      attachment: {
        job_id: jobId,
        document_id: attachmentId,
        filename,
        retry,
        audio_duration_seconds: await getUploadDurationSeconds(file),
      },
    },
    { timeout: 540000 },
  );
  return response.data;
}

export function removeAttachment(jobId: string, attachmentId: string) {
  return httpClient.delete(`${JOBS_API}/${jobId}/documents/${attachmentId}`);
}

export function retryProcessing(jobId: string, attachmentId?: string) {
  const query = attachmentId
    ? `?document_id=${encodeURIComponent(attachmentId)}`
    : "";
  return httpClient.post(`${JOBS_API}/${jobId}/retry${query}`);
}

export function startAttachmentJob(jobId: string) {
  return httpClient.post(`${JOBS_API}/${jobId}/start`);
}

export function uploadErrorMessage(error: unknown): string {
  const response = (
    error as {
      response?: { data?: { message?: string; error?: { message?: string } } };
    } | null
  )?.response?.data;
  return (
    response?.error?.message ||
    response?.message ||
    (error instanceof Error
      ? error.message
      : "The request failed. Refresh to check whether it completed.")
  );
}
