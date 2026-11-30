import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { shareJob, unshareJob } from "../api";
import { refreshRecordingAccess } from "../cache";
import type { JobShareRequest } from "@/types/api";
import { sharingToasts } from "@/lib/toast-utils";
import { refreshAnnouncements } from "@/features/announcements";

export function useShareRecording(
  jobId: string,
  jobTitle: string,
  options: {
    permissionUpdate?: boolean;
    onSuccess?: () => void;
  } = {},
) {
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: (request: JobShareRequest) => shareJob(jobId, request),
    meta: { suppressGlobalErrorToast: true },
    onSuccess: async (_response, request) => {
      await Promise.all([
        refreshRecordingAccess(client, jobId),
        refreshAnnouncements(client),
      ]);
      if (options.permissionUpdate)
        toast.success(`Permission updated for ${request.shared_user_email}`);
      else sharingToasts.granted(request.shared_user_email, jobTitle);
      options.onSuccess?.();
    },
    onError: (error, request) => {
      sharingToasts.failed(request.shared_user_email, error.message, {
        onRetry: () => mutation.mutate(request),
      });
    },
  });
  return mutation;
}

export function useUnshareRecording(jobId: string) {
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: (userEmail: string) => unshareJob(jobId, userEmail),
    meta: { suppressGlobalErrorToast: true },
    onSuccess: async (_response, userEmail) => {
      await refreshRecordingAccess(client, jobId);
      sharingToasts.revoked(userEmail);
    },
    onError: (error, userEmail) => {
      sharingToasts.failed(userEmail, error.message, {
        onRetry: () => mutation.mutate(userEmail),
      });
    },
  });
  return mutation;
}
