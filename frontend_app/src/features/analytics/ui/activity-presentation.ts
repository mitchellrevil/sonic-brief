import type { Feature } from "@/lib/telemetry";

import type { Adoption } from "../data/activity";

const featureNames: Record<Feature, string> = {
  recording_normal: "Normal recording",
  recording_hybrid: "Hybrid recording",
  system_audio: "System audio",
  voice_isolation: "Voice isolation",
  submission: "Submissions",
  processing: "Processing",
  analysis_edit: "Analysis editing",
  speaker_edit: "Speaker editing",
  reprocessing: "Reprocessing",
  analysis_chat: "Analysis chat",
  chat_patch: "Chat analysis changes",
  analysis_open: "Analysis opened",
  transcript_open: "Transcript opened",
  analysis_copy: "Analysis copied",
  transcript_copy: "Transcript copied",
  analysis_download: "Analysis download initiated",
  transcript_download: "Transcript download initiated",
  sharing_create: "Sharing created",
  sharing_remove: "Sharing removed",
  draft_resume: "Drafts resumed",
  offline_queue: "Offline submissions",
  offline_sync: "Offline sync",
  teams_import: "Teams import",
  pwa_install: "App installation",
  template_suggestion: "Template suggestions",
};

export function featureLabel(feature: Feature) {
  return featureNames[feature];
}
export function formatCount(count: number | null | undefined) {
  return count == null ? "Unknown" : count.toLocaleString("en-GB");
}
export function formatPercent(ratio: number | null) {
  return ratio == null ? "Unknown" : `${Math.round(ratio * 100)}%`;
}
export function londonDate(daysAgo = 0) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/London",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const part = (type: string) =>
    Number(parts.find((value) => value.type === type)?.value);
  return new Date(
    Date.UTC(part("year"), part("month") - 1, part("day") - daysAgo),
  )
    .toISOString()
    .slice(0, 10);
}
export function formatTimestamp(timestamp: string | null | undefined) {
  return timestamp
    ? new Date(timestamp).toLocaleString("en-GB", {
        timeZone: "Europe/London",
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "Unknown";
}
export function formatDay(day: string) {
  return new Date(`${day}T12:00:00Z`).toLocaleDateString("en-GB", {
    timeZone: "Europe/London",
    day: "numeric",
    month: "short",
  });
}

export function activityTrend(report: Adoption) {
  const observed = new Map(report.trends.map((point) => [point.day, point]));
  const points = [];
  for (
    let date = new Date(`${report.start_date}T12:00:00Z`);
    date.toISOString().slice(0, 10) <= report.end_date;
    date.setUTCDate(date.getUTCDate() + 1)
  ) {
    const day = date.toISOString().slice(0, 10);
    const point = observed.get(day);
    points.push({
      day,
      uses: point?.total_uses ?? null,
      users: point?.successful_users ?? null,
    });
  }
  return points;
}

export function recordedOutcomes(report: Adoption) {
  const outcomes = [
    { stage: "succeeded", label: "Succeeded", color: "var(--chart-1)" },
    { stage: "failed", label: "Failed", color: "var(--chart-4)" },
    { stage: "cancelled", label: "Cancelled", color: "var(--chart-3)" },
  ] as const;
  return outcomes.map((outcome) => ({
    ...outcome,
    count: report.features.reduce(
      (total, feature) => total + (feature.stages[outcome.stage] ?? 0),
      0,
    ),
  }));
}
