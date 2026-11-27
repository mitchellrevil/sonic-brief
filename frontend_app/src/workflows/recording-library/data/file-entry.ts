import type { TeamsMeeting } from "@/features/teams";
import type { QueuedRecording } from "@/features/uploads";
import type { ListedJob, RecordingSummary } from "@/features/recordings";

export type { ListedJob, RecordingSummary } from "@/features/recordings";

/** Only jobs have job actions. Meetings and offline uploads have their own lifecycle. */
export type FileEntry =
  | { kind: "job"; id: string; recording: ListedJob; meeting?: TeamsMeeting }
  | {
      kind: "meeting";
      id: string;
      recording: RecordingSummary;
      meeting: TeamsMeeting;
    }
  | {
      kind: "queued";
      id: string;
      recording: RecordingSummary;
      upload: QueuedRecording;
    };

export function queuedFileEntry(upload: QueuedRecording): FileEntry {
  return {
    kind: "queued",
    id: upload.id,
    upload,
    recording: {
      id: upload.id,
      displayname: upload.metadata.fileName ?? upload.metadata.categoryName,
      status: "queued",
      created_at: upload.createdAt,
    },
  };
}
