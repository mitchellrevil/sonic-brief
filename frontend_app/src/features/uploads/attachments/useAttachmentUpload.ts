import { useCallback, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import {
  attachmentJobKey,
  createAttachmentJob,
  getAttachmentJob,
  startAttachmentJob,
  uploadAttachment,
  uploadErrorMessage,
} from "./api";
import { allAttachmentsUploaded } from "./types";
import type { AttachmentJob, AttachmentMetadata, AttachmentProgress } from "./types";
import { recordingsKeys } from "@/features/recordings/data/keys";

/** Submit a complete batch. Leave partial batches open for recovery. */
export function useAttachmentUpload() {
  const cache = useQueryClient();
  const uploading = useRef(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState<AttachmentProgress>({});
  const [interruptedFiles, setInterruptedFiles] = useState<
    Partial<Record<string, string>>
  >({});

  const upload = useCallback(
    async (files: Array<File>, metadata: AttachmentMetadata) => {
      if (uploading.current || jobId) return;
      uploading.current = true;
      setBusy(true);
      setError("");
      setInterruptedFiles({});
      try {
        const job = await createAttachmentJob(files, metadata);
        setJobId(job.id);
        const key = attachmentJobKey(job.id);
        cache.setQueryData(key, { ...job, is_owned: true });
        for (const [index, attachment] of (job.documents || []).entries()) {
          if (attachment.status !== "pending") continue;
          setProgress({ [attachment.id]: 0 });
          try {
            const updated = await uploadAttachment(
              job.id,
              attachment.id,
              files[index],
              {
                onProgress: (percentage) =>
                  setProgress({ [attachment.id]: percentage }),
              },
            );
            await cache.cancelQueries({ queryKey: key });
            cache.setQueryData(key, { ...updated, is_owned: true });
          } catch (failure) {
            const saved = await getAttachmentJob(job.id).catch(() => undefined);
            if (saved) {
              await cache.cancelQueries({ queryKey: key });
              cache.setQueryData(key, saved);
            }
            const status = saved?.documents?.find(
              (doc) => doc.id === attachment.id,
            )?.status;
            if (!status || status === "pending") {
              setInterruptedFiles((current) => ({
                ...current,
                [attachment.id]: uploadErrorMessage(failure),
              }));
            }
          } finally {
            setProgress({});
          }
        }
        const ready = allAttachmentsUploaded(cache.getQueryData<AttachmentJob>(key));
        if (ready) {
          setFinalizing(true);
          await startAttachmentJob(job.id);
        }
        void cache.invalidateQueries({ queryKey: recordingsKeys.base() });
        return ready ? job.id : undefined;
      } catch (failure) {
        setError(uploadErrorMessage(failure));
      } finally {
        uploading.current = false;
        setFinalizing(false);
        setBusy(false);
      }
    },
    [cache, jobId],
  );

  const reset = useCallback(() => {
    if (uploading.current) return;
    setJobId(null);
    setError("");
    setProgress({});
    setInterruptedFiles({});
  }, []);

  return { jobId, busy, finalizing, error, progress, interruptedFiles, upload, reset };
}
