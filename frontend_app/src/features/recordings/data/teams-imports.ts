import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getTeamsImportJobs } from "./api";
import { recordingsKeys } from "./keys";
import type { TeamsImportJob } from "./api";

/** Owns the recording side of meeting import reconciliation; no Teams SDK dependency. */
export function useTeamsImportRecords(enabled: boolean, userId?: string) {
  const client = useQueryClient();
  const queryKey = recordingsKeys.teamsImports(userId);
  const query = useQuery({
    queryKey,
    queryFn: getTeamsImportJobs,
    enabled,
    staleTime: 30 * 1000,
    refetchInterval: (current) => current.state.data?.some((job) =>
      ["queued", "uploaded", "pending", "processing", "transcribing", "transcribed", "analysing"].includes(job.status),
    ) ? 5000 : false,
    retry: false,
    meta: { suppressGlobalErrorToast: true },
  });

  return {
    ...query,
    markImported: (input: { eventId: string; jobId: string; title: string; filename: string }) => {
      client.setQueryData<Array<TeamsImportJob>>(queryKey, (jobs = []) => [
        {
          id: input.jobId,
          teams_event_id: input.eventId,
          source: { kind: "teams", event_id: input.eventId },
          displayname: input.title,
          file_name: input.filename,
          status: "queued",
          created_at: new Date().toISOString(),
        },
        ...jobs.filter((job) => job.id !== input.jobId),
      ]);
    },
  };
}
