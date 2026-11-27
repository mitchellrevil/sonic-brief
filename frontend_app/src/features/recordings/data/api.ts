import {
  DirectUploadUnavailableError,
  UploadCancelledError,
  isUploadCancelledError,
  throwIfUploadCancelled,
  transferFileToBlob,
} from "./renewable-blob-upload";
import { completeUploadedFile, validateUploadCompletion } from './upload-completion';
import type { UploadCompletionPayload, UploadedBlobCompletion } from './upload-completion';
import type { AudioListValues } from "@/shared/schema/audio-list.schema";
import type { AudioUploadMetadata } from "@/types/audio-upload";
import type {
  AnalysisRefinementRequest,
  AnalysisRefinementResponse,
  AudioRecording,
  DeletedJobsAdminResponse,
  JobDeleteResponse,
  JobShareRequest,
  JobShareResponse,
  JobSharingInfo,
  PaginatedResponse,
  RecordingListItem,
  RefinementHistoryEntry,
  RefinementHistoryResponse,
  ReprocessRequest,
  ReprocessResponse,
  SharedJobsResponse,
  TeamsJobSource,
  UploadResponse,
} from "@/types/api";
import { captureException, exposeFeature, featureEvent } from "@/lib/telemetry";
import { isTeamsRecordingsEnabled } from "@/config/runtime-config";
import { 
  ADMIN_DELETED_JOBS_API, 
  ADMIN_JOB_REPROCESS_BLOB_API,
  ADMIN_PERMANENT_DELETE_API,
  JOBS_API,
  JOB_ANALYSIS_DOCUMENT_API,
  JOB_REPROCESS_API,
  JOB_STATUS_STREAM_API,
  JOB_TRANSCRIPTION_SPEAKERS_API,
  SHARED_JOBS_API,
  TRANSCRIPTION_API,
} from "@/shared/api/constants";
import { fetchWithAuth } from "@/shared/api/client/fetchClient";
import { directBackendClient, httpClient } from "@/shared/api/client/httpClient";
import { isOnline } from "@/lib/online-status";
import { queueRecording } from "@/lib/pwa-queue";
import { NetworkError } from "@/lib/errors/NetworkError";

export { UploadCancelledError, isUploadCancelledError } from "./renewable-blob-upload";

function isUploadTransportError(error: unknown): boolean {
  if (error instanceof NetworkError) return true;
  if (!error || typeof error !== "object") return false;
  const failure = error as { code?: string; message?: string };
  return failure.code === "ERR_NETWORK" || failure.code === "ECONNABORTED" ||
    failure.code === "REQUEST_SEND_ERROR" || failure.message?.includes("Network Error") === true;
}

export interface TeamsImportJob {
  source?: TeamsJobSource;
  id: string;
  teams_event_id?: string;
  file_name?: string;
  displayname?: string;
  display_name?: string;
  filename?: string;
  status: string;
  created_at: string;
  updated_at?: string;
  file_path?: string;
  audio_duration_seconds?: number;
}

export async function getTeamsImportJobs(): Promise<Array<TeamsImportJob>> {
  const response = await httpClient.get(`${JOBS_API}/teams-imports`);
  return response.data;
}

/**
 * Audio Recordings API Module
 *
 * Provides functions for managing audio recording jobs including:
 * - Fetching recordings with filters and pagination
 * - Uploading files (direct-to-blob or multipart backend upload)
 * - Soft delete and restore operations
 * - Sharing recordings with other users
 * - Chat/refinement features for analysis
 *
 * @module api/audio-recordings
 *
 * @example
 * ```tsx
 * import {
 *   getAudioRecordings,
 *   uploadFile,
 *   softDeleteJob,
 * } from '@/features/recordings/data/api';
 *
 * // Fetch recordings
 * const recordings = await getAudioRecordings({ status: 'completed' });
 *
 * // Upload a file
 * const result = await uploadFile(file, categoryId, subcategoryId);
 * ```
 *
 * @see {@link AudioRecording} for recording data structure
 * @see {@link ApiError} for error handling
 */

/**
 * Fetches audio recordings with optional filters and pagination.
 *
 * Supports filtering by status, search text, and date ranges.
 * Search is applied by the backend before pagination.
 *
 * @param {Object} [filters] - Filter and pagination options
 * @param {number} [filters.page] - Page number (1-indexed)
 * @param {number} [filters.per_page] - Items per page
 * @param {string} [filters.search] - Search text for display names
 * @param {string} [filters.status] - Filter by job status
 *
 * @returns {Promise<PaginatedResponse<AudioRecording> | Array<AudioRecording>>} Recordings data
 *
 * @throws {ApiError} When the API request fails
 * @throws {NetworkError} When the network is unavailable
 *
 * @example
 * ```tsx
 * import { getAudioRecordings } from '@/features/recordings/data/api';
 *
 * // Fetch all recordings
 * const all = await getAudioRecordings();
 *
 * // Fetch with pagination and filter
 * const page = await getAudioRecordings({
 *   page: 1,
 *   per_page: 25,
 *   status: 'completed',
 *   search: 'meeting notes',
 * });
 * ```
 *
 * @see {@link AudioRecording} for recording data structure
 */
export async function getAudioRecordings(
  filters: AudioListValues & { page?: number; per_page?: number } = {}
): Promise<PaginatedResponse<AudioRecording> | Array<AudioRecording>> {
  const { page, per_page, search, ...filterParams } = filters;
  
  const params: Record<string, any> = {};
  
  Object.entries(filterParams).forEach(([key, value]) => {
    if (typeof value === "string" && value.trim() === "") return;
    params[key] = value;
  });
  
  if (typeof per_page === "number") {
    params.limit = per_page;
  }
  if (typeof search === "string" && search.trim().length > 0) {
    params.search = search.trim();
  }
  if (typeof page === "number" && typeof per_page === "number") {
    params.offset = (page - 1) * per_page;
  }

  const response = await httpClient.get(JOBS_API, { params });
  const data = response.data as PaginatedResponse<AudioRecording>;

  return data;
}

/**
 * Fetches the transcription text for a recording.
 *
 * @param {string} id - The recording job ID
 *
 * @returns {Promise<string>} The transcription text content
 *
 * @throws {ApiError} When the recording is not found or not transcribed
 * @throws {NetworkError} When the network is unavailable
 *
 * @example
 * ```tsx
 * import { getAudioTranscription } from '@/features/recordings/data/api';
 *
 * const transcription = await getAudioTranscription('job-123');
 * console.log(transcription);
 * ```
 */
export async function getAudioTranscription(id: string, signal?: AbortSignal, documentId?: string) {
  const url = TRANSCRIPTION_API(id) + (documentId ? `?document_id=${encodeURIComponent(documentId)}` : "");
  const response = await httpClient.get<string>(url, { responseType: 'text', signal });
  return response.data || '';
}

function stripUrlQuery(value?: string): string | undefined {
  if (!value) {
    return undefined;
  }
  const clean = value.split("?", 1)[0].split("#", 1)[0];
  return clean || undefined;
}

export async function downloadAnalysisDocument(jobId: string, analysisFilePath?: string): Promise<Blob> {
  const cleanAnalysisFilePath = stripUrlQuery(analysisFilePath);
  const response = await httpClient.get(JOB_ANALYSIS_DOCUMENT_API(jobId), {
    params: cleanAnalysisFilePath ? { analysis_file_path: cleanAnalysisFilePath } : undefined,
    responseType: 'blob',
  });
  return response.data instanceof Blob
    ? response.data
    : new Blob([response.data], {
        type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      });
}

export async function updateTranscriptionSpeakerNames(
  jobId: string,
  speakerNames: Record<string, string>
): Promise<{ status: number; transcription: string }> {
  const actionId = featureEvent("speaker_edit", "attempted", { job_id: jobId });
  const response = await httpClient.patch(JOB_TRANSCRIPTION_SPEAKERS_API(jobId), {
    speaker_names: speakerNames,
  }, { headers: { "X-Activity-ID": actionId } });
  return response.data;
}

/**
 * Requests analysis refinement for a recording.
 *
 * Allows users to request modifications to the AI analysis
 * based on their feedback or additional instructions.
 *
 * @param {string} jobId - The recording job ID
 * @param {AnalysisRefinementRequest} request - Refinement details
 *
 * @returns {Promise<AnalysisRefinementResponse>} Refinement result
 *
 * @throws {ApiError} When the request fails
 *
 * @example
 * ```tsx
 * import { refineAnalysis } from '@/features/recordings/data/api';
 *
 * const result = await refineAnalysis('job-123', {
 *   instruction: 'Focus more on action items',
 * });
 * ```
 */
export async function refineAnalysis(
  jobId: string,
  request: AnalysisRefinementRequest
): Promise<AnalysisRefinementResponse> {
  const response = await httpClient.post(
    `${JOBS_API}/${jobId}/refinements`,
    request
  );
  return response.data;
}

/**
 * Reprocesses a recording job with new parameters.
 *
 * Durably queues analysis reprocessing with different settings.
 *
 * @param {string} jobId - The recording job ID
 * @param {ReprocessRequest} request - Reprocessing options
 *
 * @returns {Promise<ReprocessResponse>} Reprocessing result
 *
 * @throws {ApiError} When reprocessing fails
 *
 * @example
 * ```tsx
 * import { reprocessJob } from '@/features/recordings/data/api';
 *
 * const result = await reprocessJob('job-123', {
 *   use_gpt4o_audio: true,
 * });
 * ```
 */
export async function reprocessJob(
  jobId: string,
  request: ReprocessRequest
): Promise<ReprocessResponse> {
  exposeFeature("reprocessing", { job_id: jobId });
  const actionId = featureEvent("reprocessing", "attempted", { job_id: jobId, initiator: "user" });
  const response = await httpClient.post(JOB_REPROCESS_API(jobId), request, {
    headers: { "Idempotency-Key": actionId, "X-Activity-ID": actionId },
  });
  return response.data;
}

/**
 * Admin endpoint to retry/reprocess a job by resubmitting the blob.
 * 
 * This downloads the original blob, reuploads it, resets the job to 'queued' status,
 * clears all analysis data, and lets the Azure Functions blob trigger handle reprocessing.
 * Results in a single attempt from scratch (full retranscription + analysis).
 * 
 * @param {string} jobId - The job ID to retry
 * @returns {Promise<ReprocessResponse>} Reprocessing result
 * 
 * @throws {ApiError} When reprocessing fails
 * 
 * @example
 * ```typescript
 * import { adminReprocessJob } from '@/features/recordings/data/api';
 * 
 * const result = await adminReprocessJob('job-123');
 * ```
 */
export async function adminReprocessJob(jobId: string): Promise<ReprocessResponse> {
  const response = await httpClient.post(ADMIN_JOB_REPROCESS_BLOB_API(jobId), {});
  return response.data;
}

export async function getRefinementHistory(
  jobId: string
): Promise<RefinementHistoryResponse> {
  const response = await httpClient.get(
    `${JOBS_API}/${jobId}/refinements`
  );
  return response.data;
}

export async function getRefinementSuggestions(jobId: string): Promise<{
  status: string;
  job_id: string;
  suggestions: Array<string>;
}> {
  const response = await httpClient.get(
    `${JOBS_API}/${jobId}/refinements/suggestions`
  );
  return response.data;
}

/**
 * Upload a file using direct-to-blob strategy with automatic fallback to the
 * multipart backend upload.
 *
 * Direct-to-blob flow:
 *   1. Request an upload token to get a SAS URL
 *   2. PUT file directly to Azure Blob Storage via SAS URL
 *   3. Complete the upload so the backend verifies the blob and creates the job
 *
 * Benefits: file transferred once (browserâ†’blob), no backend memory pressure,
 * bypasses Static Web App 30 MB limit, accepts files up to 1 GiB.
 *
 * @param {File} file - The audio file to upload
 * @param {string} prompt_category_id - Category for the prompt template
 * @param {string} prompt_subcategory_id - Subcategory for the prompt template
 * @param {Record<string, any>} [preSessionFormData] - Pre-session form responses
 * @param {Function} [onProgress] - Progress callback with loaded/total/percentage
 * @param {AudioUploadMetadata} [uploadMetadata] - Additional upload metadata
 *
 * @returns {Promise<UploadResponse>} Upload result with job ID
 *
 * @throws {ApiError} When upload fails (auth, server error)
 * @throws {NetworkError} When offline (will queue for later if PWA enabled)
 *
 * @example
 * ```tsx
 * import { uploadFile } from '@/features/recordings/data/api';
 *
 * const result = await uploadFile(
 *   audioFile,
 *   'category-123',
 *   'subcategory-456',
 *   { meetingType: 'standup' },
 *   (progress) => setProgress(progress.percentage)
 * );
 *
 * if (result.queued) {
 *   console.log('Offline - queued for later upload');
 * } else {
 *   console.log(`Job created: ${result.job_id}`);
 * }
 * ```
 *
 * @see {@link UploadResponse} for response structure
 * @see {@link queueRecording} for offline queue handling
 */
export async function uploadFile(
  file: File,
  prompt_category_id: string,
  prompt_subcategory_id: string,
  preSessionFormData?: Record<string, any>,
  onProgress?: (progress: { loaded: number; total: number; percentage: number }) => void,
  uploadMetadata?: AudioUploadMetadata,
  signal?: AbortSignal,
  onPhaseChange?: (phase: "uploading" | "finalizing") => void,
  recoveryOptions: {
    queueWhenOffline?: boolean;
    onBlobUploaded?: (receipt: UploadedBlobCompletion) => Promise<void>;
  } = {},
): Promise<UploadResponse> {
  throwIfUploadCancelled(signal);
  const source = uploadMetadata?.teams_event_id ? "teams" : uploadMetadata?.recording_settings?.capture_mode ? "recording" : "upload";
  exposeFeature("submission", { source, template_id: prompt_subcategory_id });
  exposeFeature("processing", { source, template_id: prompt_subcategory_id });
  if (source === "teams" && isTeamsRecordingsEnabled()) exposeFeature("teams_import", { template_id: prompt_subcategory_id });
  const uploadActionId = featureEvent("submission", "attempted", { source, template_id: prompt_subcategory_id }, uploadMetadata?.activity_action_id);
  uploadMetadata = { ...uploadMetadata, activity_action_id: uploadActionId };
  if (source === "teams" && isTeamsRecordingsEnabled()) featureEvent("teams_import", "attempted", { source, template_id: prompt_subcategory_id }, uploadActionId);

  try {
    return await uploadFileDirect(
      file,
      prompt_category_id,
      prompt_subcategory_id,
      preSessionFormData,
      onProgress,
      uploadMetadata,
      signal,
      onPhaseChange,
      uploadActionId,
      recoveryOptions.onBlobUploaded,
    );
  } catch (directError: any) {
    if (isUploadCancelledError(directError, signal)) {
      featureEvent("submission", "cancelled", { source, template_id: prompt_subcategory_id }, uploadActionId);
      throw new UploadCancelledError();
    }

    // If the direct upload infrastructure isn't available, use the multipart
    // backend upload path.
    if (directError instanceof DirectUploadUnavailableError && !recoveryOptions.onBlobUploaded) {
      console.warn('[upload] Direct upload not available, using multipart upload');
      try {
        return await uploadFileMultipart(
          file,
          prompt_category_id,
          prompt_subcategory_id,
          preSessionFormData,
          onProgress,
          uploadMetadata,
          signal,
          uploadActionId,
          recoveryOptions.queueWhenOffline !== false,
        );
      } catch (error) {
        featureEvent("submission", isUploadCancelledError(error, signal) ? "cancelled" : "failed", { source, template_id: prompt_subcategory_id }, uploadActionId);
        if (!isUploadCancelledError(error, signal)) captureException(error, { action_id: uploadActionId });
        throw error;
      }
    }

    // Check for Network Error (Offline)
    if (recoveryOptions.queueWhenOffline !== false && isUploadTransportError(directError)) {
      try {
        const offline = !(await isOnline());
        throwIfUploadCancelled(signal);

        if (offline) {
          const queuedId = await queueRecording(file, {
            categoryId: prompt_category_id,
            subcategoryId: prompt_subcategory_id,
            preSessionData: preSessionFormData,
            timestamp: Date.now(),
            fileName: file.name,
            uploadMetadata,
          });

          return {
            job_id: queuedId,
            status: "queued",
            message: "Recording queued for upload",
            queued: true,
          };
        }
      } catch (queueError) {
        if (isUploadCancelledError(queueError, signal)) throw new UploadCancelledError();
        featureEvent("offline_queue", "failed", { template_id: prompt_subcategory_id }, uploadActionId);
        captureException(queueError, { action_id: uploadActionId });
        // fall through
      }
    }

    // For other errors (auth, server error, rate-limit) propagate as-is
    featureEvent("submission", "failed", { source, template_id: prompt_subcategory_id }, uploadActionId);
    captureException(directError, { action_id: uploadActionId });
    throw directError;
  }
}

/**
 * Direct-to-blob upload: request a SAS token, upload straight to Azure Storage,
 * then notify the backend to create the job record.
 */
async function uploadFileDirect(
  file: File,
  prompt_category_id: string,
  prompt_subcategory_id: string,
  preSessionFormData?: Record<string, any>,
  onProgress?: (progress: { loaded: number; total: number; percentage: number }) => void,
  uploadMetadata?: AudioUploadMetadata,
  signal?: AbortSignal,
  onPhaseChange?: (phase: "uploading" | "finalizing") => void,
  uploadActionId?: string,
  onBlobUploaded?: (receipt: UploadedBlobCompletion) => Promise<void>,
): Promise<UploadResponse> {
  onPhaseChange?.("uploading");
  const { blob_url, filename } = await transferFileToBlob(file, {
    signal,
    actionId: uploadActionId,
    onProgress: (loaded) => onProgress?.({
      loaded, total: file.size, percentage: file.size > 0 ? loaded / file.size * 100 : 0,
    }),
  });

  onPhaseChange?.("finalizing");
  const completePayload: UploadCompletionPayload = {
    blob_url,
    filename,
    prompt_category_id,
    prompt_subcategory_id,
    pre_session_form_data: preSessionFormData && Object.keys(preSessionFormData).length > 0
      ? preSessionFormData
      : undefined,
  };

  if (uploadMetadata?.audio_duration_seconds !== undefined) {
    completePayload.audio_duration_seconds = uploadMetadata.audio_duration_seconds;
  }
  if (uploadMetadata?.audio_duration_minutes !== undefined) {
    completePayload.audio_duration_minutes = uploadMetadata.audio_duration_minutes;
  }
  if (uploadMetadata?.recording_settings) {
    completePayload.recording_settings = uploadMetadata.recording_settings;
  }
  if (uploadMetadata?.recording_consent) {
    completePayload.recording_consent = uploadMetadata.recording_consent;
  }

  if (uploadMetadata?.teams_event_id) {
    completePayload.teams_event_id = uploadMetadata.teams_event_id;
  }
  // Match the JSON request exactly and detach it from mutable form/metadata state.
  const receipt: UploadedBlobCompletion = {
    payload: JSON.parse(JSON.stringify(completePayload)) as UploadCompletionPayload,
    actionId: uploadActionId,
  };
  validateUploadCompletion(receipt);
  await onBlobUploaded?.(receipt);
  throwIfUploadCancelled(signal);
  return completeUploadedFile(receipt, signal);
}

/**
 * Multipart upload: sends the entire file through the backend API.
 */
async function uploadFileMultipart(
  file: File,
  prompt_category_id: string,
  prompt_subcategory_id: string,
  preSessionFormData?: Record<string, any>,
  onProgress?: (progress: { loaded: number; total: number; percentage: number }) => void,
  uploadMetadata?: AudioUploadMetadata,
  signal?: AbortSignal,
  uploadActionId?: string,
  queueWhenOffline = true,
): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("prompt_category_id", prompt_category_id);
  formData.append("prompt_subcategory_id", prompt_subcategory_id);

  if (preSessionFormData && Object.keys(preSessionFormData).length > 0) {
    formData.append("pre_session_form_data", JSON.stringify(preSessionFormData));
  }
  if (uploadMetadata?.recording_consent) {
    formData.append("recording_consent", JSON.stringify(uploadMetadata.recording_consent));
  }
  if (uploadMetadata?.teams_event_id) {
    formData.append("teams_event_id", uploadMetadata.teams_event_id);
  }

  try {
    const response = await directBackendClient.post(JOBS_API, formData, {
      signal,
      headers: {
        "Content-Type": "multipart/form-data",
        "X-Activity-ID": uploadActionId,
      },
      onUploadProgress: (progressEvent) => {
        if (onProgress && progressEvent.total) {
          const percentage = (progressEvent.loaded / progressEvent.total) * 100;
          onProgress({
            loaded: progressEvent.loaded,
            total: progressEvent.total,
            percentage,
          });
        }
      },
    });

    throwIfUploadCancelled(signal);

    const rawData = response.data;
    if (rawData && !rawData.job_id && rawData.id) {
      rawData.job_id = rawData.id;
    }
    return rawData as UploadResponse;
  } catch (error: any) {
    if (isUploadCancelledError(error, signal)) {
      throw new UploadCancelledError();
    }
    if (queueWhenOffline && isUploadTransportError(error)) {
      try {
        const offline = !(await isOnline());

        if (offline) {
          const queuedId = await queueRecording(file, {
            categoryId: prompt_category_id,
            subcategoryId: prompt_subcategory_id,
            preSessionData: preSessionFormData,
            timestamp: Date.now(),
            fileName: file.name,
            uploadMetadata,
          });

          return {
            job_id: queuedId,
            status: "queued",
            message: "Recording queued for upload",
            queued: true,
          };
        }
      } catch (queueError) {
        featureEvent("offline_queue", "failed", { template_id: prompt_subcategory_id }, uploadActionId);
        captureException(queueError, { action_id: uploadActionId });
        // fall through
      }
    }

    throw error;
  }
}

/**
 * Soft deletes a recording job.
 *
 * Marks the job as deleted but keeps it recoverable for a period.
 * Use `permanentDeleteJob` for permanent deletion.
 *
 * @param {string} jobId - The job ID to delete
 *
 * @returns {Promise<JobDeleteResponse>} Delete confirmation
 *
 * @throws {ApiError} When deletion fails
 *
 * @example
 * ```tsx
 * import { softDeleteJob } from '@/features/recordings/data/api';
 *
 * await softDeleteJob('job-123');
 * ```
 *
 * @see {@link restoreJob} to undo deletion
 * @see {@link permanentDeleteJob} for permanent deletion
 */
export async function softDeleteJob(jobId: string): Promise<JobDeleteResponse> {
  const response = await httpClient.delete(`${JOBS_API}/${jobId}`);
  return response.data;
}

/**
 * Restores a soft-deleted recording job.
 *
 * @param {string} jobId - The job ID to restore
 *
 * @returns {Promise<JobDeleteResponse>} Restore confirmation
 *
 * @throws {ApiError} When restoration fails
 *
 * @example
 * ```tsx
 * import { restoreJob } from '@/features/recordings/data/api';
 *
 * await restoreJob('job-123');
 * ```
 */
export async function restoreJob(jobId: string): Promise<JobDeleteResponse> {
  const response = await httpClient.post(`${JOBS_API}/${jobId}/restore`);
  return response.data;
}

export async function getDeletedJobs(limit: number = 50, offset: number = 0, userId?: string): Promise<DeletedJobsAdminResponse> {
  const params: any = { limit, offset };
  if (userId) {
    params.user_id = userId;
  }
  
  const response = await httpClient.get(ADMIN_DELETED_JOBS_API, { params });
  const data = response.data;

  let jobs: Array<any> = [];
  if (!data) {
    jobs = [];
  } else if (Array.isArray(data)) {
    jobs = data;
  } else if (Array.isArray((data).deleted_jobs)) {
    jobs = (data).deleted_jobs;
  } else if (Array.isArray((data).jobs)) {
    jobs = (data).jobs;
  } else if (Array.isArray((data).items)) {
    jobs = (data).items;
  } else if ((data).data && Array.isArray((data).data.deleted_jobs)) {
    jobs = (data).data.deleted_jobs;
  } else if ((data).data && Array.isArray((data).data.jobs)) {
    jobs = (data).data.jobs;
  } else if ((data).results && Array.isArray((data).results)) {
    jobs = (data).results;
  }

  return {
    status: 'ok',
    message: '',
    count: jobs.length,
    jobs,
    deleted_jobs: jobs,
    total_count: data.total_count || jobs.length,
  };
}

export async function permanentDeleteJob(jobId: string): Promise<JobDeleteResponse> {
  const response = await httpClient.delete(ADMIN_PERMANENT_DELETE_API(jobId));
  return response.data;
}

/**
 * Shares a recording job with another user.
 *
 * @param {string} jobId - The job ID to share
 * @param {JobShareRequest} shareRequest - Share configuration
 *
 * @returns {Promise<JobShareResponse>} Share confirmation
 *
 * @throws {ApiError} When sharing fails (user not found, already shared)
 *
 * @example
 * ```tsx
 * import { shareJob } from '@/features/recordings/data/api';
 *
 * await shareJob('job-123', {
 *   target_user_email: 'colleague@example.com',
 *   permission: 'view',
 * });
 * ```
 *
 * @see {@link unshareJob} to remove sharing
 * @see {@link getJobSharingInfo} to view current shares
 */
export async function shareJob(jobId: string, shareRequest: JobShareRequest): Promise<JobShareResponse> {
  const actionId = featureEvent("sharing_create", "attempted", { job_id: jobId });
  const response = await httpClient.post(`${JOBS_API}/${jobId}/share`, shareRequest, { headers: { "X-Activity-ID": actionId } });
  return response.data;
}

export async function unshareJob(jobId: string, targetUserEmail: string): Promise<{ status: string; message: string }> {
  const encodedEmail = encodeURIComponent(targetUserEmail);
  const actionId = featureEvent("sharing_remove", "attempted", { job_id: jobId });
  const response = await httpClient.delete(`${JOBS_API}/${jobId}/share/${encodedEmail}`, { headers: { "X-Activity-ID": actionId } });
  return response.data;
}

export async function getSharedJobs(
  params: { search?: string; scope?: "all" | "shared" | "owned"; limit?: number; offset?: number } = {},
): Promise<SharedJobsResponse> {
  const response = await httpClient.get(SHARED_JOBS_API, { params });
  return response.data;
}

export async function getJobSharingInfo(jobId: string): Promise<JobSharingInfo> {
  const response = await httpClient.get(`${JOBS_API}/${jobId}/sharing`);
  return response.data;
}

export async function fetchAudioBlob(audioURL: string): Promise<Blob> {
  const response = await fetch(audioURL);
  return await response.blob();
}

export async function fetchAudioRecordingsApi() {
  const response = await httpClient.get(JOBS_API);
  return response.data;
}

export async function fetchJobDataApi(filters?: { job_id?: string; status?: string; created_at?: string }) {
  const params: any = {
    job_id: filters?.job_id || "",
    status: filters?.status && filters.status !== "all" ? filters.status : "",
    created_at: filters?.created_at || "",
  };
  const response = await httpClient.get(JOBS_API, { params });
  return response.data.jobs || [];
}

export async function fetchTranscriptionText(url: string): Promise<string> {
  // External blob URLs don't need auth, use httpClient with text response
  const response = await httpClient.get<string>(url, { responseType: 'text' });
  return response.data;
}

export async function fetchRecordingByIdApi(recordingId: string, signal?: AbortSignal) {
  const response = await httpClient.get(`${JOBS_API}/${recordingId}`, { signal });
  return response.data.job || response.data;
}

export async function fetchAllJobsApi(
  limit: number = 50,
  offset: number = 0,
  userId?: string,
  search?: string,
): Promise<{ status: string; jobs: Array<RecordingListItem>; total_count: number }> {
  const params: any = { limit, offset };
  if (userId) {
    params.user_id = userId;
  }
  if (search?.trim()) {
    params.search = search.trim();
  }
  const response = await httpClient.get(ADMIN_DELETED_JOBS_API.replace('/deleted', ''), { params });
  return response.data;
}

interface AnalysisDocumentUpdateRequest {
  markdown_content: string;
  analysis_file_path?: string;
}

interface AnalysisDocumentUpdateResponse {
  status: string;
  message: string;
  document_url: string;
  updated_at: string;
}

export async function updateAnalysisDocument(
  jobId: string,
  textContent: string,
  analysisFilePath?: string
): Promise<AnalysisDocumentUpdateResponse> {
  const requestBody: AnalysisDocumentUpdateRequest = {
    markdown_content: textContent,
    analysis_file_path: stripUrlQuery(analysisFilePath),
  };

  const actionId = featureEvent("analysis_edit", "attempted", { job_id: jobId });
  const response = await httpClient.put(JOB_ANALYSIS_DOCUMENT_API(jobId), requestBody, { headers: { "X-Activity-ID": actionId } });
  return response.data;
}

export async function updateJobDisplayName(jobId: string, displayname: string) {
  const response = await httpClient.patch(`${JOBS_API}/${jobId}`, { displayname });
  return response.data;
}

export function getJobStatusStreamURL(jobId: string): string {
  return JOB_STATUS_STREAM_API(jobId);
}
