import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import {
  attachmentJobKey,
  getAttachmentJob,
  removeAttachment,
  retryProcessing,
  startAttachmentJob,
  uploadAttachment,
  uploadErrorMessage,
} from "./api";
import { allAttachmentsUploaded } from "./types";
import type { AttachmentJob, AttachmentProgress, SourceAttachment } from "./types";
import { recordingsKeys } from "@/features/recordings/data/keys";

/** Server state owns retry allowances; the browser only submits recovery actions. */
export function useJobRecovery(
  jobId: string,
  uploading = false,
  reviewDraft = false,
) {
  const cache = useQueryClient();
  const acting = useRef(false);
  const key = attachmentJobKey(jobId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState<AttachmentProgress>({});
  const { data: job, refetch } = useQuery({
    queryKey: key,
    queryFn: () => getAttachmentJob(jobId),
    initialData: () => reviewDraft ? undefined : cache.getQueryData<AttachmentJob>(recordingsKeys.single(jobId)),
    enabled: !uploading,
    staleTime: reviewDraft ? 5000 : 0,
    refetchInterval: ({ state: { data } }) =>
      data &&
      [
        "uploaded",
        "queued",
        "transcribing",
        "transcribed",
        "analysing",
      ].includes(data.status)
        ? 5000
        : false,
  });

  async function act(action: () => Promise<unknown>, refresh = true) {
    if (acting.current) return false;
    acting.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
      if (refresh) await refetch();
      await cache.invalidateQueries({ queryKey: recordingsKeys.base() });
      return true;
    } catch (failure) {
      setError(uploadErrorMessage(failure));
      await refetch();
      return false;
    } finally {
      setProgress({});
      acting.current = false;
      setBusy(false);
    }
  }

  return {
    job,
    busy,
    error,
    progress,
    start: () => act(() => startAttachmentJob(jobId)),
    retry: (attachmentId?: string) =>
      act(() => retryProcessing(jobId, attachmentId)),
    remove: (attachmentId: string) =>
      act(() => removeAttachment(jobId, attachmentId)),
    upload: (attachment: SourceAttachment, file: File, onStarted?: () => void) =>
      act(async () => {
        const { data: saved } = await refetch({ throwOnError: true });
        const current = saved?.documents?.find(
          (doc) => doc.id === attachment.id,
        );
        if (!saved?.document_draft || current?.status !== attachment.status)
          return;
        setProgress({ [attachment.id]: 0 });
        const updated = await uploadAttachment(jobId, attachment.id, file, {
          retry: current.status !== "pending",
          onProgress: (percentage) =>
            setProgress({ [attachment.id]: percentage }),
        });
        await cache.cancelQueries({ queryKey: key });
        cache.setQueryData(key, { ...updated, is_owned: true });
        if (onStarted && allAttachmentsUploaded(updated)) {
          await startAttachmentJob(jobId);
          if (!reviewDraft) await refetch();
          onStarted();
        }
      }, false),
  };
}
