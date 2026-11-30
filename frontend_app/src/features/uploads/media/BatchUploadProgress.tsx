import { Upload } from "lucide-react";

import { JobRecoveryPanel } from "./JobRecoveryPanel";
import { UploadProgressDialog, UploadProgressSimulator } from "./UploadProgressSimulator";
import type { useAttachmentUpload } from "../attachments/useAttachmentUpload";
import {
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

export function BatchUploadProgress({
  batch,
  files,
  onBack,
  onReset,
  onStarted,
}: {
  batch: ReturnType<typeof useAttachmentUpload>;
  files: Array<File>;
  onBack: () => void;
  onReset: () => void;
  onStarted: (jobId: string) => void;
}) {
  const { jobId } = batch;
  const failedToCreate = !batch.busy && !batch.jobId;
  if (batch.finalizing || failedToCreate) {
    const total = files.reduce((size, file) => size + file.size, 0);
    return (
      <UploadProgressSimulator
        isActive={batch.finalizing}
        isFinalizing={batch.finalizing}
        fileCount={files.length}
        fileName={`${files.length} files`}
        progress={batch.finalizing ? { loaded: total, total, percentage: 100 } : undefined}
        errorMessage={failedToCreate ? batch.error : undefined}
        onClose={onBack}
        onDismiss={failedToCreate ? onBack : undefined}
        onSubmitAnother={onReset}
      />
    );
  }

  return (
    <UploadProgressDialog hideClose>
      <DialogHeader className="space-y-2 text-left">
        <div className="flex items-center gap-2">
          <Upload className="text-primary size-5" aria-hidden />
          <DialogTitle>{batch.busy ? "Uploading files…" : "Review uploads"}</DialogTitle>
        </div>
        <DialogDescription>
          {`${files.length} files selected`}
        </DialogDescription>
      </DialogHeader>
      <div className="space-y-3 py-2">
        {batch.error && (
          <p
            role="alert"
            className="border-destructive/30 bg-destructive/10 text-destructive rounded-md border px-3 py-2 text-sm"
          >
            {batch.error}
          </p>
        )}
        {jobId ? (
          <JobRecoveryPanel
            jobId={jobId}
            uploading={batch.busy}
            uploadProgress={batch.progress}
            selectedFiles={files}
            interruptedFiles={batch.interruptedFiles}
            onStarted={() => onStarted(jobId)}
            onBack={onBack}
            onReset={onReset}
          />
        ) : (
          <p role="status" className="text-muted-foreground text-sm">
            Preparing upload…
          </p>
        )}
      </div>
    </UploadProgressDialog>
  );
}
