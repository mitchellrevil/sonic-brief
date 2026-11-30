import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { permanentDeleteJob, restoreJob, softDeleteJob } from "../api";
import { applyRecordingDeletion, applyRecordingRestoration } from "../cache";
import { fileToasts } from "@/lib/toast-utils";
import { useUndoManager } from "@/hooks/useUndoManager";

export function useRestoreRecording(jobTitle?: string) {
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: (jobId: string) => restoreJob(jobId),
    meta: { suppressGlobalErrorToast: true },
    onSuccess: async (_response, jobId) => {
      await applyRecordingRestoration(client, jobId);
      toast.success(
        jobTitle ? `${jobTitle} restored` : "Job restored successfully!",
      );
    },
    onError: (error, jobId) => {
      toast.error("Failed to restore recording", {
        description: error.message,
        action: { label: "Retry", onClick: () => mutation.mutate(jobId) },
      });
    },
  });
  return mutation;
}

export function useDeleteRecording(jobId: string, jobTitle: string, onDeleted?: () => void) {
  const client = useQueryClient();
  const { registerOperation } = useUndoManager({ defaultTimeout: 10000 });
  const restore = useRestoreRecording(jobTitle);
  return useMutation({
    mutationFn: () => softDeleteJob(jobId),
    meta: { suppressGlobalErrorToast: true },
    onSuccess: async () => {
      await applyRecordingDeletion(client, jobId);
      const undo = registerOperation<void>({
        id: `delete-job-${jobId}`,
        execute: () => Promise.resolve(),
        revert: () => restore.mutate(jobId),
        timeout: 10000,
      });
      fileToasts.deleted(jobTitle, { onUndo: undo });
      // The dialog closes before the request completes; mutation callbacks survive unmount.
      onDeleted?.();
    },
    onError: (error) => {
      toast.error(`Failed to delete ${jobTitle}`, {
        description: error.message,
      });
    },
  });
}

export function usePermanentlyDeleteRecording() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => permanentDeleteJob(jobId),
    meta: { suppressGlobalErrorToast: true },
    onSuccess: async (_response, jobId) => {
      await applyRecordingDeletion(client, jobId);
      toast.success("Job permanently deleted!");
    },
    onError: (error) => {
      toast.error(`Failed to permanently delete job: ${error.message}`);
    },
  });
}
