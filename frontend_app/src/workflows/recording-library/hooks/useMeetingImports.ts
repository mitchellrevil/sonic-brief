import type { TeamsMeeting } from "@/features/teams";
import { useTeamsRecordings } from "@/features/teams";
import { getTeamsEventId, useTeamsImportRecords } from "@/features/recordings";
import { useAuthSession } from "@/shared/session/hooks/useAuthSession";

/** Combines independent meeting discovery with Sonic's persisted import history. */
export function useMeetingImports(enabled: boolean, meetingId?: string) {
  const { user } = useAuthSession();
  const active = enabled && user?.auth_source === "entra";
  const imports = useTeamsImportRecords(active, user?.user_id);
  const importedIds = new Set((imports.data ?? []).flatMap((job) => {
    const id = getTeamsEventId(job);
    return id ? [id] : [];
  }));
  const discovery = useTeamsRecordings(enabled, meetingId, {
    excludedMeetingIds: importedIds,
    mediaEnabled: !imports.isPending,
  });
  const canProcess = !imports.isPending && !imports.isError;
  return {
    ...discovery,
    importedJobs: active ? imports.data ?? [] : [],
    canProcess,
    error: discovery.error ?? (active && imports.error
      ? "Unable to check previously processed Teams meetings. Refresh before processing a meeting again."
      : null),
    isRefreshing: discovery.isRefreshing || (active && imports.isFetching),
    markImported: (meeting: TeamsMeeting, jobId: string, filename: string) => {
      imports.markImported({ eventId: meeting.id, title: meeting.subject, jobId, filename });
    },
    refresh: () => {
      if (!discovery.canRefresh) return;
      discovery.refresh();
      imports.refetch().catch(() => undefined);
    },
    process: (meeting: TeamsMeeting) => {
      if (canProcess && !importedIds.has(meeting.id)) discovery.process(meeting);
    },
  };
}
