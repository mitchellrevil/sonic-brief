import type { QueryKey } from "@tanstack/react-query";
import type { AudioListValues } from "@/shared/schema/audio-list.schema";

export const recordingsKeys = {
  // Canonical base for recordings queries.
  base: () => ["sonic-brief", "audio-recordings"] as const,
  teamsImports: (userId?: string) => ["sonic-brief", "audio-recordings", "teams-imports", userId] as const,

  // List / paginated views
  list: (page = 1, perPage = 12, filters: AudioListValues = {}) => ["sonic-brief", "audio-recordings", page, perPage, filters] as const,
  infinite: (pageSize = 12, filters: AudioListValues = {}) => ["sonic-brief", "audio-recordings", "infinite", pageSize, filters] as const,

  // Single recording
  single: (id: string) => ["sonic-brief", "audio-recordings", "single", id] as const,
  transcription: (id: string) => ["sonic-brief", "audio-recordings", "transcription", id] as const,

  // Shared jobs.
  sharedJobs: (page = 1, perPage = 12, search = "", scope = "all") =>
    ["sonic-brief", "shared-jobs", page, perPage, search, scope] as const,

  // Analysis refinement
  analysisBase: () => ["sonic-brief", "analysis-refinement"] as const,
  analysisHistory: (jobId: string) =>
    ["sonic-brief", "analysis-refinement", "history", jobId] as const,
  analysisSuggestions: (jobId: string) =>
    ["sonic-brief", "analysis-refinement", "suggestions", jobId] as const,

  // Deleted / admin views
  deletedJobs: (page = 1, perPage = 20, user = "all") => ["sonic-brief", "deleted-jobs", page, perPage, user] as const,
  adminAllJobs: (page = 1, perPage = 20, user = "all", search = "") =>
    ["sonic-brief", "adminAllJobs", page, perPage, user, search] as const,

  // Job sharing info (preserve existing shape used across the app/tests)
  jobSharingInfo: (jobId: string) => ["jobSharingInfo", jobId] as const,
};

export type RecordingsKeyFactory = typeof recordingsKeys;

type RecordingQueryFamily =
  | { kind: "list"; source: "ordinary" | "infinite" | "shared" | "admin" | "deleted" | "teams" }
  | { kind: "detail" | "transcription" | "analysis" | "sharing"; jobId: string };

/** Query-key layout is an implementation detail of the recording data layer. */
export function recordingQueryFamily(key: QueryKey): RecordingQueryFamily | undefined {
  if (key[0] === "jobSharingInfo" && typeof key[1] === "string") {
    return { kind: "sharing", jobId: key[1] };
  }
  if (key[0] !== "sonic-brief") return undefined;
  if (key[1] === "shared-jobs") return { kind: "list", source: "shared" };
  if (key[1] === "adminAllJobs") return { kind: "list", source: "admin" };
  if (key[1] === "deleted-jobs") return { kind: "list", source: "deleted" };
  if (key[1] === "analysis-refinement" && typeof key[3] === "string") {
    return { kind: "analysis", jobId: key[3] };
  }
  if (key[1] !== "audio-recordings") return undefined;
  if (typeof key[2] === "number") return { kind: "list", source: "ordinary" };
  if (key[2] === "infinite") return { kind: "list", source: "infinite" };
  if (key[2] === "teams-imports") return { kind: "list", source: "teams" };
  if (key[2] === "single" && typeof key[3] === "string") return { kind: "detail", jobId: key[3] };
  if (key[2] === "transcription" && typeof key[3] === "string") return { kind: "transcription", jobId: key[3] };
  return undefined;
}
