import { recordingQueryFamily, recordingsKeys } from "./keys";
import type { QueryClient, QueryFilters } from "@tanstack/react-query";


/** Name-bearing families only: transcription/analysis and other details are untouched. */
export function recordingNameQueries(jobId: string): QueryFilters {
  return {
    predicate: ({ queryKey }) => {
      const family = recordingQueryFamily(queryKey);
      return (
        family?.kind === "list" ||
        (family?.kind === "detail" && family.jobId === jobId)
      );
    },
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function renameItem(value: unknown, jobId: string, name: string): unknown {
  if (!isRecord(value) || value.id !== jobId) return value;
  return {
    ...value,
    displayname: name,
    ...("display_name" in value ? { display_name: name } : {}),
  };
}

function renameList(data: unknown, jobId: string, name: string): unknown {
  if (Array.isArray(data))
    return data.map((item: unknown) => renameItem(item, jobId, name));
  if (!isRecord(data)) return data;
  const updated = { ...data };
  // These are the supported recording response envelopes, not an arbitrary tree walk.
  for (const field of [
    "jobs",
    "shared_jobs",
    "owned_jobs_shared_with_others",
    "deleted_jobs",
  ]) {
    if (Array.isArray(data[field])) {
      updated[field] = data[field].map((item: unknown) =>
        renameItem(item, jobId, name),
      );
    }
  }
  if (Array.isArray(data.pages)) {
    updated.pages = data.pages.map((page: unknown) =>
      renameList(page, jobId, name),
    );
  }
  return updated;
}

export function applyRecordingRename(
  client: QueryClient,
  jobId: string,
  name: string,
): void {
  for (const query of client
    .getQueryCache()
    .findAll(recordingNameQueries(jobId))) {
    const family = recordingQueryFamily(query.queryKey);
    client.setQueryData<unknown>(query.queryKey, (data: unknown) =>
      family?.kind === "detail"
        ? renameItem(data, jobId, name)
        : renameList(data, jobId, name),
    );
  }
}

export function recordingListQueries(): QueryFilters {
  return {
    predicate: ({ queryKey }) =>
      recordingQueryFamily(queryKey)?.kind === "list",
  };
}

export function recordingJobQueries(jobId: string): QueryFilters {
  return {
    predicate: ({ queryKey }) => {
      const family = recordingQueryFamily(queryKey);
      return (
        family !== undefined && family.kind !== "list" && family.jobId === jobId
      );
    },
  };
}

export function recordingAccessQueries(jobId: string): QueryFilters {
  return {
    predicate: ({ queryKey }) => {
      const family = recordingQueryFamily(queryKey);
      return (
        family?.kind === "list" ||
        (family !== undefined &&
          (family.kind === "detail" || family.kind === "sharing") &&
          family.jobId === jobId)
      );
    },
  };
}

function patchDetail(
  client: QueryClient,
  jobId: string,
  patch: Record<string, unknown>,
): void {
  client.setQueryData<unknown>(recordingsKeys.single(jobId), (data: unknown) =>
    isRecord(data) ? { ...data, ...patch } : data,
  );
}

export async function applyRecordingDeletion(
  client: QueryClient,
  jobId: string,
): Promise<void> {
  // A tombstone disables mounted polling. Cancellation must not revert it.
  patchDetail(client, jobId, { deleted: true });
  const queries = recordingJobQueries(jobId);
  await client.cancelQueries(queries, { revert: false });
  client.removeQueries({
    predicate: (query) =>
      Boolean(queries.predicate?.(query)) &&
      recordingQueryFamily(query.queryKey)?.kind !== "detail",
  });
  await client.invalidateQueries(recordingListQueries());
}

export async function applyRecordingRestoration(
  client: QueryClient,
  jobId: string,
): Promise<void> {
  patchDetail(client, jobId, { deleted: false });
  await Promise.all([
    client.invalidateQueries(recordingJobQueries(jobId)),
    client.invalidateQueries(recordingListQueries()),
  ]);
}

export async function refreshRecordingAccess(
  client: QueryClient,
  jobId: string,
): Promise<void> {
  await client.invalidateQueries(recordingAccessQueries(jobId));
}

export async function beginRecordingReprocess(
  client: QueryClient,
  jobId: string,
) {
  await client.cancelQueries({
    queryKey: recordingsKeys.single(jobId),
    exact: true,
  });
  const previous: unknown = client.getQueryData(recordingsKeys.single(jobId));
  if (!isRecord(previous)) return undefined;
  patchDetail(client, jobId, {
    status: "analysing",
    analysis_in_progress: true,
  });
  return {
    status: previous.status,
    analysisInProgress: previous.analysis_in_progress,
  };
}

export function rollbackRecordingReprocess(
  client: QueryClient,
  jobId: string,
  previous: Awaited<ReturnType<typeof beginRecordingReprocess>>,
): void {
  if (previous) {
    // Restore only the fields this operation owns, preserving concurrent renames.
    patchDetail(client, jobId, {
      status: previous.status,
      analysis_in_progress: previous.analysisInProgress,
    });
  }
}

export async function refreshRecordingReprocess(
  client: QueryClient,
  jobId: string,
): Promise<void> {
  await Promise.all([
    client.invalidateQueries(recordingJobQueries(jobId)),
    client.invalidateQueries(recordingListQueries()),
  ]);
}
