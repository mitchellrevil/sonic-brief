import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { PermissionGuard } from "@/components/auth/PermissionGuard";
import { RecordingDetailsPage } from "@/features/recordings/views";
import { TeamsMeetingPreviewPage } from "@/workflows/recording-library/ui/TeamsMeetingPreviewPage";
import { PermissionLevel } from "@/types/permissions";

export const Route = createFileRoute("/_layout/audio-recordings/$id")({
  component: RecordingDetailsComponent,
  validateSearch: z.object({
    // This only selects the back link; a malformed value must not block access.
    from: z
      .enum(["files", "shared", "all-files"])
      .optional()
      .default("files")
      .catch("files"),
  }),
});

function RecordingDetailsComponent() {
  const { id } = Route.useParams();
  const { from } = Route.useSearch();
  const backTo =
    from === "shared"
      ? "/audio-recordings/shared"
      : from === "all-files"
        ? "/admin/all-jobs"
        : "/audio-recordings";

  return (
    <PermissionGuard requiredPermission={PermissionLevel.USER}>
      {id.startsWith("teams:")
        ? <TeamsMeetingPreviewPage meetingId={id.slice("teams:".length)} />
        : <RecordingDetailsPage backTo={backTo} />}
    </PermissionGuard>
  );
}
