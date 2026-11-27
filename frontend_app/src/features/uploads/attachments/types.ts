export interface UploadFailure {
  reason: string;
  retryable: boolean;
  next_action: string;
}

export interface SourceAttachment {
  id: string;
  source_id: string;
  file_name: string;
  status: string;
  text_path?: string;
  failure?: UploadFailure;
  upload_retry_count: number;
  processing_retry_count: number;
}

export interface AttachmentJob {
  id: string;
  status: string;
  document_draft?: boolean;
  documents?: Array<SourceAttachment>;
  failure?: UploadFailure;
  can_retry?: boolean;
  manual_retry_count?: number;
  is_owned?: boolean;
}

export interface AttachmentMetadata {
  prompt_category_id?: string;
  prompt_subcategory_id?: string;
  pre_session_form_data: Record<string, unknown>;
}

export type AttachmentProgress = Partial<Record<string, number>>;

export function allAttachmentsUploaded(job: AttachmentJob | undefined): boolean {
  return Boolean(
    job?.document_draft &&
    job.documents?.length &&
    job.documents.every((document) => document.status === "uploaded"),
  );
}
