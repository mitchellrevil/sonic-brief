import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { adminReprocessJob, reprocessJob } from "../api";
import {
  beginRecordingReprocess,
  refreshRecordingReprocess,
  rollbackRecordingReprocess,
} from "../cache";
import type { ReprocessRequest } from "@/types/api";

/** Retains the existing mutation interface while consolidating its cache policy. */
export function useReprocessJobMutation() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      jobId,
      request,
    }: {
      jobId: string;
      request: ReprocessRequest;
    }) => reprocessJob(jobId, request),
    meta: { suppressGlobalErrorToast: true },
    onMutate: ({ jobId, request }) =>
      request.create_new_job
        ? Promise.resolve(undefined)
        : beginRecordingReprocess(client, jobId),
    onSuccess: async (_response, { jobId, request }) => {
      await refreshRecordingReprocess(client, jobId);
      toast.success("Analysis being generated", {
        description: request.create_new_job
          ? "A new analysis has been queued and will appear when it is ready."
          : "Analysis reprocessing has been queued. This may take a few minutes.",
      });
    },
    onError: (error, { jobId }, previous) => {
      rollbackRecordingReprocess(client, jobId, previous);
      toast.error("Failed to reprocess analysis", {
        description: error.message,
      });
    },
  });
}

export function useAdminReprocessRecording() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => adminReprocessJob(jobId),
    meta: { suppressGlobalErrorToast: true },
    onSuccess: async (_response, jobId) => {
      await refreshRecordingReprocess(client, jobId);
      toast.success("Retry scheduled successfully");
    },
    onError: (error) => {
      toast.error("Failed to retry processing", { description: error.message });
    },
  });
}
