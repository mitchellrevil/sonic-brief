import type { TeamsJobSource } from "@/types/api/audio-recordings";

/** Display fields shared by persisted recordings and their UI. */
export interface RecordingSummary {
  id: string;
  displayname?: string;
  display_name?: string;
  file_name?: string;
  filename?: string;
  file_path?: string;
  status?: string;
  created_at?: string | number | null;
  updated_at?: string | number | null;
  audio_duration_seconds?: number | null;
  user_id?: string;
  user_email?: string;
  teams_event_id?: string;
  source?: TeamsJobSource;
  _ts?: number;
  expires_at?: string | null;
  ttl?: number | null;
}

export type ListedJob = RecordingSummary;
