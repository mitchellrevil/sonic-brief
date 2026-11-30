import { isSessionDestination } from "./destination";
import { httpClient } from "./httpClient";
import type { NormalizedError } from "@/lib/errors";
import type { AxiosRequestConfig } from "axios";
import { normalizeError } from "@/lib/errors";
import { getSessionToken, recoverUnauthorized, throwIfSessionCancelled } from "@/shared/session/policy";

/** Existing callers can inspect status/response and the original diagnostic. */
export class FetchError extends Error {
  readonly normalized: NormalizedError;
  readonly status?: number;
  readonly response?: Response;

  constructor(message: string, options: {
    normalized: NormalizedError;
    status?: number;
    response?: Response;
  }) {
    super(message, { cause: options.normalized.original });
    this.name = "FetchError";
    this.normalized = options.normalized;
    this.status = options.status;
    this.response = options.response;
  }
}

function canReplay(input: RequestInfo | URL, body?: BodyInit | null): boolean {
  // A Request exposes its body as a stream; do not clone/tee an unknown-size upload.
  if (body == null) return !(input instanceof Request) || input.body === null;
  return typeof body === "string" || body instanceof ArrayBuffer ||
    ArrayBuffer.isView(body) || body instanceof Blob ||
    body instanceof FormData || body instanceof URLSearchParams;
}

function responseError(response: Response, invalidated: boolean): FetchError {
  const error = Object.assign(new Error(`HTTP ${response.status}: ${response.statusText}`), {
    status: response.status,
    response,
    metadata: invalidated ? { authSessionInvalidated: true } : {},
  });
  const normalized = normalizeError(error);
  return new FetchError(normalized.userMessage, { normalized, status: response.status, response });
}

/** Returns the successful body unread; streaming and ordinary fetch share this adapter. */
export async function fetchWithAuth(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const source = input instanceof Request ? input : undefined;
  const signal = init?.signal === undefined ? source?.signal : init.signal;
  try {
    throwIfSessionCancelled(signal ?? undefined);
    const url = source?.url ?? String(input);
    const intended = isSessionDestination(url);
    const headers = new Headers(init?.headers ?? source?.headers);
    if (intended) {
      const token = await getSessionToken(signal ?? undefined);
      if (token) headers.set("Authorization", `Bearer ${token}`);
    }
    const mergedInit: RequestInit = {
      credentials: source?.credentials ?? "include",
      ...init,
      headers,
      signal,
    };
    let response = await fetch(input, mergedInit);
    throwIfSessionCancelled(signal ?? undefined);
    let invalidated = false;
    if (intended && response.status === 401) {
      const outcome = await recoverUnauthorized({
        retried: false,
        replayable: canReplay(input, init?.body),
        signal: signal ?? undefined,
      });
      invalidated = outcome.kind === "terminal";
      if (outcome.kind === "retry") {
        // The discarded 401 body is not exposed. Release it before opening another request.
        await response.body?.cancel().catch(() => undefined);
        throwIfSessionCancelled(signal ?? undefined);
        const retryHeaders = new Headers(headers);
        retryHeaders.set("Authorization", `Bearer ${outcome.token}`);
        response = await fetch(input, { ...mergedInit, headers: retryHeaders });
        throwIfSessionCancelled(signal ?? undefined);
        if (response.status === 401) {
          const terminal = await recoverUnauthorized({ retried: true, replayable: false, signal: signal ?? undefined });
          invalidated = terminal.kind === "terminal";
        }
      }
    }
    if (!response.ok) throw responseError(response, invalidated);
    return response;
  } catch (error) {
    if (error instanceof FetchError) throw error;
    const normalized = normalizeError(error);
    throw new FetchError(normalized.userMessage, { normalized });
  }
}

export async function downloadArrayBuffer(
  url: string,
  opts?: Omit<AxiosRequestConfig, "responseType">,
): Promise<ArrayBuffer> {
  const response = await httpClient.get<ArrayBuffer>(url, { ...opts, responseType: "arraybuffer" });
  return response.data;
}

export function streamWithAuth(url: string, init?: RequestInit): Promise<Response> {
  return fetchWithAuth(url, init);
}
