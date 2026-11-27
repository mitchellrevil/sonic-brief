import { BlockBlobClient } from "@azure/storage-blob";
import { ApiError } from "@/lib/errors/ApiError";
import { httpClient } from "@/shared/api/client/httpClient";
import { UPLOAD_RENEW_TOKEN_API, UPLOAD_REQUEST_TOKEN_API } from "@/shared/api/constants";

export interface UploadAuthorisation {
  sas_url: string;
  blob_url: string;
  expiry: string;
  upload_grant?: string;
}

const BLOCK_SIZE = 4 * 1024 * 1024;
const RENEW_BEFORE_MS = 2 * 60 * 1000;

/** Keep staged blocks when short-lived authorisation expires during a transfer. */
export async function uploadWithRenewal(
  file: File,
  initial: UploadAuthorisation,
  renew: (grant: string) => Promise<UploadAuthorisation>,
  options: {
    signal?: AbortSignal;
    onClient: (client: BlockBlobClient) => void;
    onProgress?: (loaded: number) => void;
  },
): Promise<void> {
  let current = initial;
  let client = new BlockBlobClient(current.sas_url);
  options.onClient(client);
  // An older API has no renewal grant. Preserve its existing upload contract
  // during a rolling deployment; upgraded APIs always return a bounded grant.
  if (!current.upload_grant) {
    await client.uploadData(file, {
      abortSignal: options.signal,
      blobHTTPHeaders: { blobContentType: file.type || "application/octet-stream" },
      blockSize: BLOCK_SIZE,
      concurrency: 4,
      onProgress: (event) => options.onProgress?.(event.loadedBytes),
    });
    return;
  }
  let refreshing: Promise<void> | undefined;
  let renewalCannotExtend = false;
  const refresh = async () => {
    if (!refreshing) {
      refreshing = (async () => {
        options.signal?.throwIfAborted();
        const next = await renew(current.upload_grant!);
        if (next.blob_url !== initial.blob_url || !Number.isFinite(Date.parse(next.expiry))
            || Date.parse(next.expiry) <= Date.now()) {
          throw new Error("Upload authorisation could not be renewed. Your recording is still available to retry.");
        }
        options.signal?.throwIfAborted();
        // In the final session window the API caps every SAS at the same
        // deadline. Repeated proactive renewal would only consume rate limits.
        renewalCannotExtend = Date.parse(next.expiry) <= Date.parse(current.expiry);
        current = next;
        client = new BlockBlobClient(current.sas_url);
        options.onClient(client);
      })().finally(() => { refreshing = undefined; });
    }
    await refreshing;
  };
  const request = async (send: (selected: BlockBlobClient) => Promise<unknown>) => {
    options.signal?.throwIfAborted();
    const remaining = Date.parse(current.expiry) - Date.now();
    if (!Number.isFinite(remaining) || remaining <= 0 || (!renewalCannotExtend && remaining <= RENEW_BEFORE_MS)) {
      await refresh();
    }
    const used = current;
    try {
      return await send(client);
    } catch (error) {
      options.signal?.throwIfAborted();
      const response = error as { statusCode?: number; code?: string };
      // A 403 before expiry may mean permissions, policy or network restrictions.
      // Retry once only when this request's SAS has actually expired.
      if (response.statusCode !== 403 || Date.now() < Date.parse(used.expiry)) throw error;
      if (current === used) await refresh();
      return await send(client);
    }
  };
  const count = Math.ceil(file.size / BLOCK_SIZE);
  const prefix = crypto.randomUUID();
  const ids = Array.from({ length: count }, (_, i) => btoa(`${prefix}-${String(i).padStart(6, "0")}`));
  const loadedByBlock = new Array<number>(count).fill(0);
  let nextIndex = 0;
  let failure: unknown;
  // Wait for every active worker before handing cancellation/failure back to
  // cleanup, so another in-flight write cannot race deletion.
  const workers = Array.from({ length: Math.min(4, count) }, async () => {
    try {
      while (nextIndex < count && !failure) {
        const index = nextIndex++;
        const block = file.slice(index * BLOCK_SIZE, (index + 1) * BLOCK_SIZE);
        const report = (bytes: number) => {
          loadedByBlock[index] = Math.max(loadedByBlock[index], Math.min(bytes, block.size));
          if (!options.signal?.aborted) options.onProgress?.(loadedByBlock.reduce((sum, value) => sum + value, 0));
        };
        await request((selected) => selected.stageBlock(ids[index], block, block.size, {
          abortSignal: options.signal,
          onProgress: (event) => report(event.loadedBytes),
        }));
        report(block.size);
      }
    } catch (error) {
      failure = error;
    }
  });
  await Promise.all(workers);
  if (failure) throw failure;
  await request((selected) => selected.commitBlockList(ids, {
    abortSignal: options.signal,
    blobHTTPHeaders: { blobContentType: file.type || "application/octet-stream" },
  }));
}

export class DirectUploadUnavailableError extends Error {}

export class UploadCancelledError extends Error {
  constructor() {
    super("Upload cancelled");
    this.name = "UploadCancelledError";
  }
}

export function isUploadCancelledError(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted || error instanceof UploadCancelledError) {
    return true;
  }

  if (!error || typeof error !== "object") {
    return false;
  }

  const cancelledError = error as { code?: string; name?: string };
  return cancelledError.code === "ERR_CANCELED" || cancelledError.name === "AbortError";
}

export function throwIfUploadCancelled(signal?: AbortSignal): void {
  if (signal?.aborted) {
    throw new UploadCancelledError();
  }
}

async function cleanupCancelledDirectUpload(blockBlobClient: BlockBlobClient): Promise<void> {
  try {
    await blockBlobClient.deleteIfExists();
  } catch {
    // Azure discards uncommitted blocks automatically. Do not hide cancellation
    // if best-effort deletion races with the aborted transfer.
  }
}

export async function transferFileToBlob(
  file: File,
  { signal, actionId, onProgress }: {
    signal?: AbortSignal;
    actionId?: string;
    onProgress?: (loaded: number) => void;
  } = {},
): Promise<{ blob_url: string; filename: string }> {
  // --- Step 1: Request a write-only SAS URL from the backend -------------
  const tokenResponse = await httpClient.post<UploadAuthorisation & { filename?: string }>(UPLOAD_REQUEST_TOKEN_API, {
    action_id: actionId,
    filename: file.name,
    content_type: file.type || undefined,
    file_size: file.size,
  }, { signal, headers: { "X-Activity-ID": actionId } }).catch((error: unknown) => {
    const status = error instanceof ApiError
      ? error.status
      : (error as { response?: { status?: number } } | null | undefined)?.response?.status;
    if (status === 404 || status === 405) throw new DirectUploadUnavailableError();
    throw error;
  });
  throwIfUploadCancelled(signal);
  const { blob_url, filename } = tokenResponse.data;

  // --- Step 2: Upload directly to Azure Blob Storage ---------------------
  let blockBlobClient: BlockBlobClient | undefined;

  try {
    await uploadWithRenewal(file, tokenResponse.data, async (grant) => {
      const response = await httpClient.post<UploadAuthorisation>(UPLOAD_RENEW_TOKEN_API, {
        upload_grant: grant, action_id: actionId,
      }, { signal, headers: { "X-Activity-ID": actionId } });
      return response.data;
    }, {
      signal,
      onClient: (client) => { blockBlobClient = client; },
      onProgress: (loaded) => {
        if (!signal?.aborted) onProgress?.(loaded);
      },
    });
  } catch (error) {
    if (isUploadCancelledError(error, signal)) {
      // The upload SAS is scoped to this one blob and includes delete permission,
      // so a cancelled transfer cannot leave a committed partial blob behind.
      if (blockBlobClient) await cleanupCancelledDirectUpload(blockBlobClient);
      throw new UploadCancelledError();
    }
    throw error;
  }

  // The transfer may resolve just before the abort is observed. Delete the now
  // committed blob before crossing the synchronous finalisation boundary.
  if (signal?.aborted) {
    if (blockBlobClient) await cleanupCancelledDirectUpload(blockBlobClient);
    throw new UploadCancelledError();
  }

  return { blob_url, filename: filename || file.name };
}
