import type { Feature } from "@/lib/telemetry";

import type { Adoption } from "../data/activity";

export const usageGroups: Array<{ name: string; features: Array<Feature> }> = [
  {
    name: "Recording and uploads",
    features: [
      "recording_normal",
      "recording_hybrid",
      "system_audio",
      "voice_isolation",
      "submission",
      "teams_import",
      "processing",
    ],
  },
  {
    name: "Working with results",
    features: [
      "analysis_open",
      "transcript_open",
      "analysis_copy",
      "transcript_copy",
      "analysis_download",
      "transcript_download",
      "reprocessing",
    ],
  },
  {
    name: "Chat and editing",
    features: ["analysis_chat", "chat_patch", "analysis_edit", "speaker_edit"],
  },
  { name: "Sharing", features: ["sharing_create", "sharing_remove"] },
  {
    name: "App and recovery",
    features: [
      "pwa_install",
      "draft_resume",
      "offline_queue",
      "offline_sync",
      "template_suggestion",
    ],
  },
];

const definitions: Record<Feature, string> = {
  recording_normal: "A nonempty normal recording completed.",
  recording_hybrid: "A nonempty hybrid recording completed.",
  system_audio: "System audio captured in a completed recording.",
  voice_isolation: "Voice isolation applied in a completed recording.",
  submission: "An audio submission accepted for processing.",
  teams_import: "A Teams import accepted for processing.",
  processing: "Processing completed.",
  analysis_open: "An analysis deliberately opened.",
  transcript_open: "A transcript deliberately opened.",
  analysis_copy: "Analysis content successfully copied to the clipboard.",
  transcript_copy: "Transcript content successfully copied to the clipboard.",
  analysis_download:
    "An analysis download initiated; saving the file cannot be confirmed.",
  transcript_download:
    "A transcript download initiated; saving the file cannot be confirmed.",
  reprocessing: "Reprocessing completed; administrator recovery is excluded.",
  analysis_chat: "A chat response completed successfully.",
  chat_patch: "An analysis change applied and saved through chat.",
  analysis_edit: "An analysis edit saved.",
  speaker_edit: "Speaker changes saved.",
  sharing_create: "Sharing created successfully.",
  sharing_remove: "Sharing removed successfully.",
  pwa_install: "App installation confirmed by the browser.",
  draft_resume: "A draft deliberately resumed.",
  offline_queue: "An offline submission saved to the queue.",
  offline_sync: "An offline submission successfully synced.",
  template_suggestion: "Template suggestions are not currently available.",
};

export function usageDefinition(feature: Feature) {
  return definitions[feature];
}

// Show only meaningful, feature-specific milestones, never aggregate event stages.
const detailMilestones: Partial<Record<Feature, Record<string, string>>> = {
  recording_normal: {
    "attempted:started": "Recording attempts",
    "succeeded:completed": "Completed recordings",
  },
  recording_hybrid: {
    "attempted:started": "Recording attempts",
    "succeeded:completed": "Completed recordings",
  },
  analysis_chat: { "succeeded:completed": "Completed responses" },
  chat_patch: {
    "exposed:offered": "Changes offered",
    "attempted:approved": "Changes approved",
    "attempted:rejected": "Changes rejected",
    "succeeded:applied": "Changes applied",
  },
  analysis_edit: { "succeeded:saved": "Saved edits" },
  speaker_edit: { "succeeded:saved": "Saved speaker changes" },
  reprocessing: {
    "succeeded:queued": "Reprocessing requests accepted",
    "succeeded:completed": "Completed reprocessing",
  },
};

export function usageDetails(row: Adoption["features"][number]) {
  const details: Array<{ label: string; count: number }> = [];
  for (const [key, label] of Object.entries(
    detailMilestones[row.feature] ?? {},
  )) {
    const count = row.milestones[key];
    if (count != null) details.push({ label, count });
  }
  const sourceNames: Record<string, string> = {
    recording: "From recordings",
    upload: "From uploaded files",
    teams: "From Teams",
  };
  for (const [source, count] of Object.entries(row.uses_by_source)) {
    if (sourceNames[source])
      details.push({ label: sourceNames[source], count });
  }
  return details;
}
