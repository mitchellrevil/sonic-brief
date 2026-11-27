import { isAxiosError } from "axios";
import type { AxiosResponse, InternalAxiosRequestConfig } from "axios";
import { mapAxiosErrorToApiError } from "@/lib/errors/errorHandler";
import { getSessionToken, recoverUnauthorized, throwIfSessionCancelled } from "@/shared/session/policy";

export interface AuthInterceptorConfig {
  retryClient: {
    request: (config: InternalAxiosRequestConfig) => Promise<AxiosResponse<unknown>>;
  };
  shouldAttachAuth?: (url?: string, baseURL?: string) => boolean;
}

export interface AuthInterceptorHandlers {
  request: (request: InternalAxiosRequestConfig) => Promise<InternalAxiosRequestConfig>;
  responseError: (error: unknown) => Promise<AxiosResponse<unknown>>;
}

type AuthRequest = InternalAxiosRequestConfig & { _retry?: boolean };

/** Axios has already transformed request data by the time its response rejects. */
function canReplay(data: unknown): boolean {
  return data == null || typeof data === "string" ||
    data instanceof ArrayBuffer || ArrayBuffer.isView(data) ||
    (typeof Blob !== "undefined" && data instanceof Blob) ||
    (typeof FormData !== "undefined" && data instanceof FormData) ||
    (typeof URLSearchParams !== "undefined" && data instanceof URLSearchParams);
}

export function createAuthInterceptor(config?: AuthInterceptorConfig): AuthInterceptorHandlers {
  const shouldAttach = (request: AuthRequest) =>
    config?.shouldAttachAuth?.(request.url, request.baseURL) ?? true;

  const request = async (requestConfig: AuthRequest): Promise<InternalAxiosRequestConfig> => {
    throwIfSessionCancelled(requestConfig.signal);
    if (!shouldAttach(requestConfig) || requestConfig._retry) return requestConfig;
    const token = await getSessionToken(requestConfig.signal);
    if (token) requestConfig.headers.Authorization = `Bearer ${token}`;
    return requestConfig;
  };

  const responseError = async (error: unknown): Promise<AxiosResponse<unknown>> => {
    if (!isAxiosError(error)) throw error;
    const original: AuthRequest | undefined = error.config;
    throwIfSessionCancelled(original?.signal);
    if (error.response?.status !== 401 || !config || !original || !shouldAttach(original)) {
      throw mapAxiosErrorToApiError(error);
    }
    const outcome = await recoverUnauthorized({
      retried: original._retry === true,
      replayable: canReplay(original.data),
      signal: original.signal,
    });
    if (outcome.kind === "retry") {
      original._retry = true;
      original.headers.Authorization = `Bearer ${outcome.token}`;
      throwIfSessionCancelled(original.signal);
      return config.retryClient.request(original);
    }
    const authError = mapAxiosErrorToApiError(error);
    if (outcome.kind === "terminal") authError.metadata.authSessionInvalidated = true;
    throw authError;
  };

  return { request, responseError };
}
