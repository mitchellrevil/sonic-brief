import { useCallback } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { updateJobDisplayName } from "../api";
import { applyRecordingRename, recordingNameQueries } from "../cache";
import type { QueryClient } from "@tanstack/react-query";

async function renameRecording(
  client: QueryClient,
  jobId: string,
  name: string,
): Promise<void> {
  const trimmedName = name.trim();
  if (!trimmedName || trimmedName.length > 255)
    throw new Error("Invalid recording name");
  await updateJobDisplayName(jobId, trimmedName);
  const queries = recordingNameQueries(jobId);
  await client.cancelQueries(queries);
  applyRecordingRename(client, jobId, trimmedName);
  await client.invalidateQueries(queries);
}

/** Upload workflows own their aggregate outcome notification, including optional naming. */
export function useRecordingRename() {
  const client = useQueryClient();
  return useCallback(
    (jobId: string, name: string) => renameRecording(client, jobId, name),
    [client],
  );
}

/** The command owns transport, cache consistency and outcome notifications. */
export function useRenameRecording(jobId: string) {
  const client = useQueryClient();
  return useMutation({
    scope: { id: `rename-recording:${jobId}` },
    meta: { suppressGlobalErrorToast: true },
    mutationFn: (name: string) => renameRecording(client, jobId, name),
    onSuccess: () => {
      toast.success("Job name updated successfully");
    },
    onError: () => {
      toast.error("Failed to update job name");
    },
  });
}
