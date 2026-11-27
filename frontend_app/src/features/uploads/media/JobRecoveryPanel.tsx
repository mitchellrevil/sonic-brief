import { ChevronDown, CircleAlert, Upload, XCircle } from "lucide-react";
import { useState } from "react";
import { useJobRecovery } from "../attachments/useJobRecovery";
import { allAttachmentsUploaded } from "../attachments/types";
import type { ReactNode } from "react";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { StatusBadge, statusBadgeVariants } from "@/components/ui/status-badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";


function uploadStatus(
  status: string,
  percentage: number | undefined,
  waiting: boolean,
) {
  if (status === "uploaded") return "Uploaded";
  if (percentage === 100) return "Confirming upload…";
  if (percentage !== undefined) return `Uploading ${percentage}%`;
  if (status === "pending")
    return waiting ? "Waiting to upload" : "Upload not confirmed";
  if (status === "upload_failed") return "Upload failed";
  if (status === "uploading") return "Waiting for upload confirmation…";
  return status.replaceAll("_", " ");
}

export function JobRecoveryPanel({
  jobId,
  uploading = false,
  uploadProgress = {},
  selectedFiles,
  interruptedFiles,
  onStarted,
  onBack,
  onReset,
  statusControl,
  statusSize = "md",
}: {
  jobId: string;
  uploading?: boolean;
  uploadProgress?: Partial<Record<string, number>>;
  selectedFiles?: Array<File>;
  interruptedFiles?: Partial<Record<string, string>>;
  onStarted?: () => void;
  onBack?: () => void;
  onReset?: () => void;
  statusControl?: ReactNode;
  statusSize?: "sm" | "md";
}) {
  const [open, setOpen] = useState(false);
  const inUpload = selectedFiles !== undefined;
  const recovery = useJobRecovery(jobId, uploading, inUpload);
  const { job, busy, error, progress } = recovery;
  if (!job || (!job.documents && !job.failure && !job.document_draft && job.status !== "queued"))
    return statusControl ?? null;
  const owner = job.is_owned === true && !uploading;
  const visibleProgress = { ...uploadProgress, ...progress };
  const files =
    job.documents?.filter(
      (file) =>
        file.status !== "removed" && (job.document_draft || !!file.failure),
    ) ?? [];
  if (
    !inUpload &&
    !files.length &&
    !job.failure &&
    !job.document_draft &&
    !(owner && job.status === "queued")
  )
    return statusControl ?? null;
  const terminal = ["completed", "failed", "error"].includes(job.status);
  const uploadedCount = files.filter(
    (file) => file.status === "uploaded",
  ).length;
  const canStart =
    uploadedCount > 0 && !files.some((file) => file.status === "uploading");
  const handleStarted = inUpload ? onStarted : () => setOpen(false);
  const start = async () => {
    if (await recovery.start()) handleStarted?.();
  };
  const allFilesReady = files.length > 0 && uploadedCount === files.length;
  const retryButton = owner && job.can_retry && (
    <Button type="button" disabled={busy} onClick={() => void recovery.retry()}>
      Retry once
    </Button>
  );
  const content = (
    <section className="space-y-3" aria-label="Documents and recovery">
      {error && <p role="alert">{error}</p>}
      {job.failure && (
        <dl className="divide-y border-b text-sm">
          <div className="grid gap-1 py-3 sm:grid-cols-[7rem_1fr] sm:gap-4">
            <dt className="text-muted-foreground font-medium">Reason</dt>
            <dd>{job.failure.reason}</dd>
          </div>
          <div className="grid gap-1 py-3 sm:grid-cols-[7rem_1fr] sm:gap-4">
            <dt className="text-muted-foreground font-medium">Next action</dt>
            <dd>
              {job.manual_retry_count
                ? "The manual retry has been used. Contact support with the job ID."
                : job.failure.next_action}
            </dd>
          </div>
        </dl>
      )}
      {inUpload && retryButton}
      {files.map((doc) => {
        const percentage = visibleProgress[doc.id];
        const used = doc.upload_retry_count + doc.processing_retry_count;
        const canRetryUpload =
          doc.status === "pending" ||
          (doc.status === "upload_failed" &&
            doc.failure?.retryable &&
            used === 0);
        const originalFile = selectedFiles?.[job.documents?.indexOf(doc) ?? -1];
        const interruption = interruptedFiles?.[doc.id];
        const processingRetry =
          terminal &&
          doc.status === "processing_failed" &&
          doc.failure?.retryable &&
          used === 0;
        return (
          <div key={doc.id} className="space-y-2 border-t pt-3">
            <p className="break-words font-medium">
              {doc.file_name}
            </p>
            <p className="text-muted-foreground text-sm" aria-live="polite">
              {uploadStatus(doc.status, percentage, uploading && !interruption)}
              {job.document_draft &&
                !uploading &&
                !busy &&
                canStart &&
                doc.status !== "uploaded" &&
                " · Will be left out of the analysis"}
            </p>
            {percentage !== undefined &&
              percentage < 100 &&
              doc.status !== "uploaded" && (
                <Progress
                  value={percentage}
                  aria-label={`Upload progress for ${doc.file_name}`}
                  className="h-2"
                />
              )}
            {doc.status === "pending" &&
              percentage === undefined &&
              interruption && (
                <p className="text-muted-foreground text-sm">{interruption}</p>
              )}
            {doc.failure && (
              <p>
                {doc.failure.reason}{" "}
                {used
                  ? "The manual retry has been used. Contact support with the job ID."
                  : doc.failure.next_action}
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              {owner &&
                job.document_draft &&
                canRetryUpload &&
                (originalFile ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-label={`Retry upload for ${doc.file_name}`}
                    disabled={busy}
                    onClick={() => void recovery.upload(doc, originalFile, onStarted)}
                  >
                    Retry upload
                  </Button>
                ) : (
                  <label
                    className={buttonVariants({
                      variant: "outline",
                      size: "sm",
                      className: "min-h-11 cursor-pointer has-focus-visible:ring-2 has-disabled:opacity-50 sm:min-h-0",
                    })}
                  >
                    <span aria-hidden="true">
                      {doc.status === "upload_failed" ? "Choose file to retry" : "Choose file"}
                    </span>
                    <input
                      type="file"
                      className="sr-only"
                      aria-label={`Choose file for ${doc.file_name}`}
                      accept=".pdf,.docx,.txt,.vtt,.wav,.mp3,.m4a,.aac,.ogg,.flac,.webm,.mp4"
                      disabled={busy}
                      onChange={(event) => {
                        const file = event.target.files?.[0];
                        if (!file) return;
                        void recovery.upload(doc, file, handleStarted);
                        event.target.value = "";
                      }}
                    />
                  </label>
                ))}
              {owner &&
                job.document_draft &&
                ["pending", "upload_failed"].includes(doc.status) && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-label={`Remove ${doc.file_name}`}
                    disabled={busy}
                    onClick={() => void recovery.remove(doc.id)}
                  >
                    Remove file
                  </Button>
                )}
              {owner && processingRetry && (
                <Button
                  type="button"
                  disabled={busy}
                  onClick={() => void recovery.retry(doc.id)}
                >
                  Retry document once
                </Button>
              )}
            </div>
          </div>
        );
      })}
      {owner && job.document_draft && (inUpload || canStart) && (
        <Button
          type="button"
          className={inUpload ? "w-full" : undefined}
          disabled={busy || !canStart}
          onClick={() => void start()}
        >
          {inUpload && allAttachmentsUploaded(job)
            ? "Retry starting analysis"
            : allFilesReady
              ? "Start analysis"
              : "Continue with successful files"}
        </Button>
      )}
      {owner && job.status === "queued" && (
        <Button
          type="button"
          variant="outline"
          disabled={busy}
          onClick={() => void start()}
        >
          Confirm processing request
        </Button>
      )}
      {inUpload && !uploading && (
        <Button
          className="w-full"
          type="button"
          variant="outline"
          disabled={busy}
          onClick={onBack}
        >
          Back to form
        </Button>
      )}
      {inUpload && owner && job.document_draft && !canStart && (
        <Button
          className="w-full"
          type="button"
          variant="ghost"
          disabled={busy}
          onClick={onReset}
        >
          Start another upload
        </Button>
      )}
    </section>
  );
  if (inUpload) return content;

  const failed = !job.document_draft && ["failed", "error"].includes(job.status);
  const draftLabel = allFilesReady ? "Ready to submit" : "Upload incomplete";
  if (job.document_draft && !owner) {
    return <StatusBadge status="pending" size={statusSize} aria-label={draftLabel}>{draftLabel}</StatusBadge>;
  }

  const title = job.document_draft
    ? "Resume upload"
    : job.failure || files.length
      ? "Error details"
      : "Confirm processing request";
  const label = job.document_draft
    ? draftLabel
    : failed
      ? "Failed"
      : files.length || job.failure
        ? "File errors"
        : "Queued";
  const Icon = job.document_draft ? Upload : failed ? XCircle : CircleAlert;

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <button
          type="button"
          className={statusBadgeVariants({
            status: job.document_draft ? "pending" : job.status === "queued" ? "queued" : "failed",
            size: statusSize,
          })}
          aria-label={`${label}. ${title}`}
        >
          <Icon aria-hidden="true" className="size-4 shrink-0" />
          {label}
          <ChevronDown aria-hidden="true" className="size-3.5 shrink-0" />
        </button>
      </DialogTrigger>
      <DialogContent {...(!job.document_draft && { "aria-describedby": undefined })}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {job.document_draft && (
            <DialogDescription>
              {uploadedCount} of {files.length} files uploaded.
            </DialogDescription>
          )}
        </DialogHeader>
        {content}
        {!job.document_draft && (
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">Close</Button>
            </DialogClose>
            {retryButton}
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  );
}
