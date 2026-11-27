import { memo } from "react";
import { Link } from "@tanstack/react-router";
import { ArrowLeft } from "lucide-react";
import { normalizeRecordingStatus } from "../../data/recording-status";
import { TranscriptionStatusPopover } from "./TranscriptionStatusPopover";
import type { RecordingSummary } from "../../data/summary";
import { JobRecoveryPanel } from "@/features/uploads/views";
import { RecordingNameEditor } from "@/features/recordings/ui/RecordingNameEditor";
import { PageHeading } from "@/components/ui/page-heading";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { StatusBadge } from "@/components/ui/status-badge";
import { useIsMobile } from "@/hooks/useMobile";
import { getDisplayName } from "@/lib/display-name-utils";


interface RecordingHeaderProps {
  recording: RecordingSummary;
  isTinyScreen: boolean;
  backTo?: "/audio-recordings" | "/audio-recordings/shared" | "/admin/all-jobs";
  showTranscriptionPopover?: boolean;
  onDismissTranscriptionPopover?: () => void;
  readOnlyName?: boolean;
  sourceNames?: Array<string>;
  showRecovery?: boolean;
}

/**
 * Recording page header with navigation, breadcrumb, and status
 * Fully responsive with mobile-first design
 */
export const RecordingHeader = memo(function RecordingHeaderView({
  recording,
  isTinyScreen,
  backTo = "/audio-recordings",
  showTranscriptionPopover,
  onDismissTranscriptionPopover,
  readOnlyName = false,
  sourceNames,
  showRecovery = false,
}: RecordingHeaderProps) {
  const status = normalizeRecordingStatus(recording.status);
  const storedName = getDisplayName(recording);
  const useSourceTitle = sourceNames?.length && storedName === recording.file_name &&
    /^\d+ (documents?|files?)$/i.test(storedName);
  const displayName = useSourceTitle
    ? sourceNames.slice(0, 2).join(" & ") + (sourceNames.length > 2 ? ` +${sourceNames.length - 2}` : "")
    : storedName;
  const isMobile = useIsMobile();
  const backLabel =
    backTo === "/audio-recordings/shared"
      ? "Shared"
      : backTo === "/admin/all-jobs"
        ? "All Files"
        : "My Files";
  const statusSize = isTinyScreen || isMobile ? "sm" : "md";
  const statusControl = (
    <Popover
      open={showTranscriptionPopover}
      onOpenChange={(open) => {
        if (!open && onDismissTranscriptionPopover) {
          onDismissTranscriptionPopover();
        }
      }}
    >
      <PopoverTrigger asChild>
        <div>
          <StatusBadge
            status={status}
            size={statusSize}
            showIcon={!isTinyScreen}
            animate={
              status === "processing" ||
              status === "analysing" ||
              status === "transcribing"
            }
          />
        </div>
      </PopoverTrigger>
      <PopoverContent
        side="bottom"
        align="end"
        sideOffset={8}
        className="w-auto border-0 bg-transparent p-0 shadow-none"
      >
        <TranscriptionStatusPopover
          open={showTranscriptionPopover ?? false}
          onOpenChange={(open) => {
            if (!open && onDismissTranscriptionPopover) {
              onDismissTranscriptionPopover();
            }
          }}
        />
      </PopoverContent>
    </Popover>
  );
  return (
    <header aria-label="File details" className="bg-background sticky top-0 z-40">
      <PageHeading
        bleed={false}
        titleElement="div"
        title={
          <div className="min-w-0 space-y-1 text-left">
            <Link to={backTo} aria-label={`Back to ${backLabel}`}
              className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1.5 rounded-sm text-sm font-medium focus-visible:outline-2">
              <ArrowLeft aria-hidden="true" className="size-4" />
              {backLabel}
            </Link>
            <div role="heading" aria-level={1} aria-label={displayName} className="min-w-0 flex-1 overflow-hidden">
              {readOnlyName ? (
                <span
                  className={`block truncate ${isTinyScreen ? "xs:text-sm text-xs" : "xs:text-lg text-base sm:text-xl md:text-2xl"}`}
                >
                  {displayName}
                </span>
              ) : (
                <RecordingNameEditor
                  job={recording}
                  displayName={displayName}
                  className={`block truncate ${isTinyScreen ? "xs:text-sm text-xs" : "xs:text-lg text-base sm:text-xl md:text-2xl"} max-w-full overflow-hidden text-ellipsis whitespace-nowrap`}
                  showEditIcon
                />
              )}
            </div>
          </div>
        }
        actions={
          <div className="xs:gap-2 relative flex flex-shrink-0 items-center gap-1.5">
            {showRecovery ? (
              <JobRecoveryPanel
                key={recording.id}
                jobId={recording.id}
                statusControl={statusControl}
                statusSize={statusSize}
              />
            ) : statusControl}
          </div>
        }
        className="bg-background/95"
      />
    </header>
  );
});
