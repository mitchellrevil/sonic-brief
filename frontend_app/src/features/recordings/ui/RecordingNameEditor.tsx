import { useRenameRecording } from "../data/commands/rename";
import type { EditableDisplayNameProps } from "@/components/ui/editable-display-name";
import { EditableDisplayName } from "@/components/ui/editable-display-name";
import { getDisplayName } from "@/lib/display-name-utils";


interface RecordingNameEditorProps extends Omit<
  EditableDisplayNameProps,
  "displayName" | "onSave"
> {
  displayName?: string;
  job: Parameters<typeof getDisplayName>[0] & { id: string };
}

export function RecordingNameEditor({
  job,
  displayName,
  ...props
}: RecordingNameEditorProps) {
  const { mutateAsync } = useRenameRecording(job.id);
  return (
    <EditableDisplayName
      {...props}
      displayName={displayName ?? getDisplayName(job)}
      onSave={mutateAsync}
    />
  );
}
