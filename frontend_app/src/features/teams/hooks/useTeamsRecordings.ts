import { useEffect, useMemo, useRef, useState } from "react";
import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { toast } from "sonner";
import {
  downloadTeamsTranscript,
  getMeetingMedia,
  getRecentTeamsMeetingCandidates,
  getTeamsGraphErrorMessage,
  getTeamsMeetingById,
  isMeetingAccessDenied,
} from "../data/api";
import type { TeamsMeeting, TeamsTranscriptBundle } from "../data/types";
import {
  isMicrosoftAuthConfigured,
  teamsGraphScopes,
  teamsRecordingGraphScopes,
} from "@/shared/session/config/msal";
import { useAuthSession } from "@/shared/session/hooks/useAuthSession";
import { useMicrosoftGraphToken } from "@/shared/session/hooks/useMicrosoftAccessToken";


// Keep four meetings in flight, releasing a slot as soon as each finishes.
// Each meeting has its own query cache and renders independently.
function meetingRequestQueue() {
  let active = 0;
  const waiting: Array<() => void> = [];
  return async <T>(request: () => Promise<T>): Promise<T> => {
    if (active >= 4)
      await new Promise<void>((resolve) => waiting.push(resolve));
    else active += 1;
    try {
      return await request();
    } finally {
      const next = waiting.shift();
      if (next) next();
      else active -= 1;
    }
  };
}

export interface SelectedTeamsTranscript {
  meeting: TeamsMeeting;
  bundle: TeamsTranscriptBundle;
}

export function useTeamsRecordings(enabled: boolean, meetingId?: string, options?: {
  excludedMeetingIds?: ReadonlySet<string>;
  mediaEnabled?: boolean;
}) {
  const queryClient = useQueryClient();
  const runMeetingRequest = useMemo(meetingRequestQueue, []);
  const [visibleCount, setVisibleCount] = useState(8);
  const { user, isLoading: isAuthLoading } = useAuthSession();
  const isEntraUser = user?.auth_source === "entra";
  const token = useMicrosoftGraphToken(
    teamsGraphScopes,
    enabled && isEntraUser && isMicrosoftAuthConfigured,
  );
  const recordingToken = useMicrosoftGraphToken(
    teamsRecordingGraphScopes,
    enabled && isEntraUser && isMicrosoftAuthConfigured,
  );
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  const [selectedTranscript, setSelectedTranscript] =
    useState<SelectedTeamsTranscript | null>(null);
  const [deniedMeetingIds, setDeniedMeetingIds] = useState<Array<string>>([]);
  const ready = enabled && isEntraUser && Boolean(token.accessToken);
  const recordingAvailable = Boolean(recordingToken.accessToken);

  const excludedIds = options?.excludedMeetingIds ?? new Set<string>();
  const mediaEnabled = options?.mediaEnabled ?? true;

  const candidatesQuery = useQuery({
    queryKey: ["teams", "calendar-candidates", user?.user_id, 90],
    queryFn: ({ signal }) =>
      getRecentTeamsMeetingCandidates(token.getAccessToken, new Date(), {
        signal,
        onMeetings: (meetings) => {
          if (!signal.aborted)
            queryClient.setQueryData(
              ["teams", "calendar-candidates", user?.user_id, 90],
              meetings,
            );
        },
      }),
    enabled: ready && !meetingId,
    staleTime: 5 * 60 * 1000,
    retry: false,
    meta: { suppressGlobalErrorToast: true },
  });
  const candidates = candidatesQuery.data ?? [];
  const visibleCandidates = candidates.slice(0, visibleCount);
  const meetingQueries = useQueries({
    queries: visibleCandidates.map((meeting) => ({
      queryKey: [
        "teams",
        "meeting-media",
        user?.user_id,
        meeting.id,
        meeting.lastModifiedDateTime,
        recordingAvailable,
      ],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        runMeetingRequest(() => {
          signal.throwIfAborted();
          return getMeetingMedia(
            token.getAccessToken,
            meeting,
            recordingToken.accessToken ? recordingToken.getAccessToken : null,
            signal,
          );
        }),
      enabled:
        ready &&
        !meetingId &&
        mediaEnabled &&
        !excludedIds.has(meeting.id),
      initialData: () => {
        if (!recordingAvailable) return undefined;
        const transcriptMeeting = queryClient.getQueryData<TeamsMeeting | null>(
          [
            "teams",
            "meeting-media",
            user?.user_id,
            meeting.id,
            meeting.lastModifiedDateTime,
            false,
          ],
        );
        return transcriptMeeting?.transcriptIds?.length
          ? transcriptMeeting
          : undefined;
      },
      staleTime: 5 * 60 * 1000,
      retry: false,
      meta: { suppressGlobalErrorToast: true },
      refetchOnWindowFocus: false,
    })),
  });
  const detailQuery = useQuery({
    queryKey: [
      "teams",
      "meeting",
      user?.user_id,
      meetingId,
      recordingAvailable,
    ],
    queryFn: () =>
      getTeamsMeetingById(
        token.getAccessToken,
        meetingId!,
        recordingToken.accessToken ? recordingToken.getAccessToken : null,
      ),
    enabled:
      ready &&
      Boolean(meetingId) &&
      mediaEnabled &&
      !excludedIds.has(meetingId!),
    initialData: () =>
      queryClient
        .getQueriesData<TeamsMeeting | null>({
          queryKey: ["teams", "meeting-media", user?.user_id],
        })
        .map(([, data]) => data)
        .find((meeting) => meeting?.id === meetingId),
    staleTime: 5 * 60 * 1000,
    retry: false,
    meta: { suppressGlobalErrorToast: true },
  });
  const transcriptMutation = useMutation({
    meta: { suppressGlobalErrorToast: true },
    mutationFn: (meeting: TeamsMeeting) =>
      downloadTeamsTranscript(
        token.getAccessToken,
        meeting,
        recordingToken.accessToken ? recordingToken.getAccessToken : null,
      ),
    onSuccess: (bundle, meeting) => {
      if (!enabledRef.current) return;
      if (bundle.source === "transcript" && !bundle.hasSpeakerAttribution)
        toast.warning("Teams supplied this transcript without speaker names.");
      setSelectedTranscript({ meeting, bundle });
    },
    onError: (error, meeting) => {
      if (isMeetingAccessDenied(error) && meeting.transcriptIds?.length) {
        setDeniedMeetingIds((ids) =>
          ids.includes(meeting.id) ? ids : [...ids, meeting.id],
        );
      }
    },
  });

  useEffect(() => {
    if (!enabled) {
      setSelectedTranscript(null);
      setDeniedMeetingIds([]);
    }
  }, [enabled]);

  const activeError = meetingId
    ? detailQuery.error
    : meetingQueries.find((query) => query.error)?.error;
  let error: string | null = null;
  if (enabled && !isAuthLoading) {
    if (!isMicrosoftAuthConfigured || !isEntraUser) {
      error = "Sign in with your Microsoft work account to see Teams meetings.";
    } else if (!token.isLoading && (token.error || !token.accessToken)) {
      error =
        "Ask your administrator to enable Teams transcript access for Sonic Brief.";
    } else if (candidatesQuery.error && !meetingId) {
      error = getTeamsGraphErrorMessage(candidatesQuery.error);
    } else if (activeError) {
      error = getTeamsGraphErrorMessage(activeError);
    } else if (transcriptMutation.error) {
      error = getTeamsGraphErrorMessage(transcriptMutation.error);
    }
  }

  const meetings = meetingId
    ? detailQuery.data
      ? [detailQuery.data]
      : []
    : visibleCandidates.flatMap((meeting, index) => {
        if (excludedIds.has(meeting.id)) return [meeting];
        const result = meetingQueries[index].data;
        return result ? [result] : [];
      });
  const waitingForMeetings = meetingId
    ? detailQuery.isPending
    : !mediaEnabled || candidatesQuery.isPending ||
      meetingQueries.some((query) => query.isFetching);
  return {
    candidates,
    calendarComplete: candidatesQuery.isSuccess && !candidatesQuery.isFetching,
    canRefresh: ready,
    meetings: enabled && isEntraUser ? meetings : [],
    isLoading:
      enabled &&
      (isAuthLoading ||
        (isEntraUser &&
          (token.isLoading ||
            (Boolean(token.accessToken) && waitingForMeetings)))),
    isRefreshing:
      enabled &&
      (candidatesQuery.isFetching ||
        detailQuery.isFetching ||
        meetingQueries.some((query) => query.isFetching)),
    hasMoreMeetings: !meetingId && visibleCount < candidates.length,
    isLoadingMoreMeetings: meetingQueries.some((query) => query.isFetching),
    loadMoreMeetings: () => setVisibleCount((count) => count + 8),
    error,
    recordingWarning:
      enabled &&
      token.accessToken &&
      !recordingToken.isLoading &&
      !recordingToken.accessToken
        ? "Teams recordings are unavailable until an administrator grants recording access. Available transcripts can still be processed."
        : null,
    refresh: () => {
      if (!ready) return;
      if (meetingId) void detailQuery.refetch();
      else {
        void candidatesQuery.refetch();
        void queryClient.invalidateQueries({
          queryKey: ["teams", "meeting-media", user.user_id],
        });
      }
    },
    process: (meeting: TeamsMeeting) => {
      if (!mediaEnabled || excludedIds.has(meeting.id)) return;
      transcriptMutation.mutate(meeting);
    },
    isProcessing: transcriptMutation.isPending,
    processingMeetingId: transcriptMutation.isPending
      ? transcriptMutation.variables.id
      : null,
    selectedTranscript: enabled ? selectedTranscript : null,
    deniedMeetingIds: enabled ? deniedMeetingIds : [],
    closeTranscript: () => setSelectedTranscript(null),
  };
}
