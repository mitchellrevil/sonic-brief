/**
 * HTTP client interceptor coverage.
 *
 * These tests focus on the shared auth/error interceptor behavior that both
 * frontend axios clients depend on.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AxiosHeaders } from "axios";
import { apiPath } from "../apiPaths";
import type { AxiosError, InternalAxiosRequestConfig } from "axios";
import { AuthInteractionRequiredError, getAccessToken } from "@/shared/session/lib/auth-token";
import { ApiError } from "@/lib/errors/ApiError";
import { NetworkError } from "@/lib/errors/NetworkError";


vi.mock("@/shared/session/lib/auth-token", () => ({
  getAccessToken: vi.fn(),
  AuthInteractionRequiredError: class extends Error {},
}));

const mockGetAccessToken = vi.mocked(getAccessToken);
const mockLocationReplace = vi.fn();
const mockLocalStorageRemove = vi.fn();
const mockSessionStorageGetItem = vi.fn();
const mockSessionStorageSetItem = vi.fn();
const mockSessionStorageRemoveItem = vi.fn();
const mockSessionStorageClear = vi.fn();
const mockDispatchEvent = vi.fn();

Object.defineProperty(globalThis, "window", {
  value: {
    location: {
      origin: "http://localhost:3000",
      pathname: "/dashboard",
      search: "",
      replace: mockLocationReplace,
    },
    localStorage: {
      getItem: vi.fn(),
      setItem: vi.fn(),
      removeItem: mockLocalStorageRemove,
    },
    sessionStorage: {
      getItem: mockSessionStorageGetItem,
      setItem: mockSessionStorageSetItem,
      removeItem: mockSessionStorageRemoveItem,
      clear: mockSessionStorageClear,
    },
    dispatchEvent: mockDispatchEvent,
  },
  writable: true,
  configurable: true,
});

Object.defineProperty(globalThis, "localStorage", {
  value: globalThis.window.localStorage,
  writable: true,
  configurable: true,
});

Object.defineProperty(globalThis, "sessionStorage", {
  value: globalThis.window.sessionStorage,
  writable: true,
  configurable: true,
});

describe("HTTP client interceptors", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetAccessToken.mockReset();
    mockGetAccessToken.mockResolvedValue(null);
    window.location.pathname = "/dashboard";
    window.location.search = "";
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe("createAuthInterceptor", () => {
    it("invalidates once when initial token acquisition requires interaction", async () => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      mockGetAccessToken.mockRejectedValue(new AuthInteractionRequiredError());
      const interceptor = createAuthInterceptor({ retryClient: { request: vi.fn() } });
      await expect(interceptor.request({ url: apiPath("/data"), headers: {} } as InternalAxiosRequestConfig)).rejects.toBeInstanceOf(AuthInteractionRequiredError);
      expect(mockDispatchEvent.mock.calls.filter(([event]) => event.type === "auth:session-invalidated")).toHaveLength(1);
    });

    it.each(["initial", "refresh"] as const)("cancels during %s token acquisition without retry or invalidation", async (phase) => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      let rejectToken!: (reason: unknown) => void;
      mockGetAccessToken.mockReturnValue(new Promise((_resolve, reject) => { rejectToken = reject; }));
      const controller = new AbortController();
      const retryClient = { request: vi.fn() };
      const interceptor = createAuthInterceptor({ retryClient });
      const request: InternalAxiosRequestConfig = { url: apiPath("/data"), headers: new AxiosHeaders(), signal: controller.signal };
      const work = phase === "initial" ? interceptor.request(request) : interceptor.responseError(createMockAxiosError(401, {}, request));
      const assertion = expect(work).rejects.toMatchObject({ name: "AbortError" });
      controller.abort();
      await assertion;
      // A late MSAL rejection must stay handled and cannot sign the user out.
      rejectToken(new AuthInteractionRequiredError());
      await Promise.resolve();
      expect(retryClient.request).not.toHaveBeenCalled();
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("does no token work for an already cancelled request", async () => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      const controller = new AbortController();
      controller.abort();
      const interceptor = createAuthInterceptor({ retryClient: { request: vi.fn() } });
      await expect(interceptor.request({ headers: new AxiosHeaders(), signal: controller.signal })).rejects.toMatchObject({ name: "AbortError" });
      expect(mockGetAccessToken).not.toHaveBeenCalled();
    });

    it("does not replay a consumed or streaming body after renewal", async () => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      mockGetAccessToken.mockResolvedValue("renewed");
      const retryClient = { request: vi.fn() };
      const interceptor = createAuthInterceptor({ retryClient });
      const body = new ReadableStream({ start(controller) { controller.close(); } });
      const request = { headers: {}, data: body } as InternalAxiosRequestConfig;
      await expect(interceptor.responseError(createMockAxiosError(401, {}, request))).rejects.toMatchObject({ status: 401, metadata: {} });
      expect(mockGetAccessToken).toHaveBeenCalledWith({ forceRefresh: true });
      expect(retryClient.request).not.toHaveBeenCalled();
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it.each(["json", "multipart"])("preserves %s body and renewed token through Axios retry interceptors", async (kind) => {
      const { createClient } = await import("@/shared/api/client/createClient");
      mockGetAccessToken.mockResolvedValueOnce("expired").mockResolvedValueOnce("renewed");
      const client = createClient();
      const requests: Array<InternalAxiosRequestConfig> = [];
      client.defaults.adapter = (request) => {
        requests.push({ ...request, headers: request.headers.concat() });
        if (requests.length === 1) return Promise.reject(createMockAxiosError(401, {}, request));
        return Promise.resolve({ status: 200, statusText: "OK", data: "success", headers: {}, config: request });
      };
      const form = new FormData();
      form.set("name", "recording");
      const data = kind === "json" ? { name: "recording" } : form;
      await expect(client.post(apiPath("/data"), data, kind === "multipart" ? { headers: { "Content-Type": "multipart/form-data" } } : undefined)).resolves.toMatchObject({ data: "success" });
      expect(requests).toHaveLength(2);
      expect(requests[0].headers.Authorization).toBe("Bearer expired");
      expect(requests[1].headers.Authorization).toBe("Bearer renewed");
      expect(requests[1].data).toEqual(requests[0].data);
      expect(mockGetAccessToken).toHaveBeenCalledTimes(2);
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("stops after a retry is cancelled without invalidating the session", async () => {
      const { createClient } = await import("@/shared/api/client/createClient");
      mockGetAccessToken.mockResolvedValue("token");
      const controller = new AbortController();
      const client = createClient();
      let attempts = 0;
      client.defaults.adapter = (request) => {
        attempts++;
        if (attempts === 1) return Promise.reject(createMockAxiosError(401, {}, request));
        controller.abort();
        return Promise.reject(controller.signal.reason);
      };
      await expect(client.get(apiPath("/data"), { signal: controller.signal })).rejects.toMatchObject({ name: "AbortError" });
      expect(attempts).toBe(2);
      expect(mockGetAccessToken).toHaveBeenCalledTimes(2);
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("creates request and response handlers", async () => {
      const { createAuthInterceptor } =
        await import("@/shared/api/client/interceptors/authInterceptor");

      const interceptor = createAuthInterceptor({
        retryClient: { request: vi.fn() },
      });

      expect(typeof interceptor.request).toBe("function");
      expect(typeof interceptor.responseError).toBe("function");
    });

    it("attaches bearer tokens to requests", async () => {
      const { createAuthInterceptor } =
        await import("@/shared/api/client/interceptors/authInterceptor");

      mockGetAccessToken.mockResolvedValue("token-123");

      const requestConfig = {
        url: apiPath("/data"),
        headers: {} as InternalAxiosRequestConfig["headers"],
      } as InternalAxiosRequestConfig;

      const interceptor = createAuthInterceptor({
        retryClient: { request: vi.fn() },
      });

      const result = await interceptor.request(requestConfig);

      expect(mockGetAccessToken).toHaveBeenCalledWith();
      expect(result.headers.Authorization).toBe("Bearer token-123");
    });

    it("skips auth attachment when configured to do so", async () => {
      const { createAuthInterceptor } =
        await import("@/shared/api/client/interceptors/authInterceptor");

      const requestConfig = {
        url: "https://external.example.com/data",
        headers: {} as InternalAxiosRequestConfig["headers"],
      } as InternalAxiosRequestConfig;

      const interceptor = createAuthInterceptor({
        retryClient: { request: vi.fn() },
        shouldAttachAuth: () => false,
      });

      const result = await interceptor.request(requestConfig);

      expect(mockGetAccessToken).not.toHaveBeenCalled();
      expect(result.headers.Authorization).toBeUndefined();
    });

    it("retries once with a forced token refresh after a 401", async () => {
      const { createAuthInterceptor } =
        await import("@/shared/api/client/interceptors/authInterceptor");

      mockGetAccessToken.mockResolvedValueOnce("refreshed-token");

      const retryClient = {
        request: vi.fn().mockResolvedValue({ data: "success" }),
      };

      const requestConfig = {
        url: apiPath("/data"),
        headers: {} as InternalAxiosRequestConfig["headers"],
      } as InternalAxiosRequestConfig;

      const interceptor = createAuthInterceptor({
        retryClient,
      });

      const error = createMockAxiosError(
        401,
        { message: "Unauthorized" },
        requestConfig,
      );

      await interceptor.responseError(error);

      expect(mockGetAccessToken).toHaveBeenCalledWith({ forceRefresh: true });
      expect(retryClient.request).toHaveBeenCalledWith(
        expect.objectContaining({
          _retry: true,
          headers: expect.objectContaining({
            Authorization: "Bearer refreshed-token",
          }),
        }),
      );
    });

    it("does not retry requests already marked as retried", async () => {
      const { createAuthInterceptor } =
        await import("@/shared/api/client/interceptors/authInterceptor");

      const retryClient = {
        request: vi.fn(),
      };

      const interceptor = createAuthInterceptor({
        retryClient,
      });

      const requestConfig = {
        url: apiPath("/data"),
        headers: {} as InternalAxiosRequestConfig["headers"],
        _retry: true,
      } as InternalAxiosRequestConfig;

      const error = createMockAxiosError(
        401,
        { message: "Unauthorized" },
        requestConfig,
      );

      await expect(interceptor.responseError(error)).rejects.toBeInstanceOf(
        ApiError,
      );
      expect(retryClient.request).not.toHaveBeenCalled();
      expect(mockGetAccessToken).not.toHaveBeenCalledWith({
        forceRefresh: true,
      });
      expect(mockLocalStorageRemove).toHaveBeenCalledWith("user");
      expect(mockDispatchEvent).toHaveBeenCalledWith(expect.objectContaining({ type: "auth:session-invalidated" }));
    });

    it("invalidates client auth state when interactive sign-in is required", async () => {
      const { createAuthInterceptor } =
        await import("@/shared/api/client/interceptors/authInterceptor");

      mockGetAccessToken.mockRejectedValue(new AuthInteractionRequiredError());

      const interceptor = createAuthInterceptor({
        retryClient: { request: vi.fn() },
      });

      const requestConfig = {
        url: apiPath("/data"),
        headers: {} as InternalAxiosRequestConfig["headers"],
      } as InternalAxiosRequestConfig;

      const error = createMockAxiosError(
        401,
        { message: "Unauthorized" },
        requestConfig,
      );

      await expect(interceptor.responseError(error)).rejects.toBeInstanceOf(
        ApiError,
      );

      expect(mockLocalStorageRemove).toHaveBeenCalledWith("permission");
      expect(mockLocalStorageRemove).toHaveBeenCalledWith("user");
      expect(mockLocalStorageRemove).toHaveBeenCalledWith("profile");
      expect(mockSessionStorageRemoveItem).toHaveBeenCalledWith(
        "sonic_brief_password_auth_token",
      );
      expect(mockDispatchEvent).toHaveBeenCalledWith(expect.objectContaining({ type: "sonic:auth-session-cleared" }));
      expect(mockDispatchEvent).toHaveBeenCalledWith(expect.objectContaining({ type: "auth:session-invalidated" }));
      expect(mockLocationReplace).not.toHaveBeenCalled();
    });

    it.each([
      new NetworkError("Microsoft is temporarily unreachable"),
      new Error("Unexpected token renewal failure"),
    ])("preserves the session and diagnostic when renewal fails: %s", async (refreshError) => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      mockGetAccessToken.mockRejectedValue(refreshError);
      const retryClient = { request: vi.fn() };
      const interceptor = createAuthInterceptor({ retryClient });
      const requestConfig = { url: apiPath("/data"), headers: {} } as InternalAxiosRequestConfig;

      await expect(interceptor.responseError(createMockAxiosError(401, {}, requestConfig))).rejects.toBe(refreshError);
      expect(retryClient.request).not.toHaveBeenCalled();
      expect(mockLocalStorageRemove).not.toHaveBeenCalled();
      expect(mockSessionStorageRemoveItem).not.toHaveBeenCalled();
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("requires sign-in without retrying when renewal returns no token", async () => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      const retryClient = { request: vi.fn() };
      const interceptor = createAuthInterceptor({ retryClient });
      const requestConfig = { url: apiPath("/data"), headers: { Authorization: "Bearer expired" } } as InternalAxiosRequestConfig;

      await expect(interceptor.responseError(createMockAxiosError(401, {}, requestConfig))).rejects.toMatchObject({
        status: 401, metadata: { authSessionInvalidated: true },
      });
      expect(retryClient.request).not.toHaveBeenCalled();
      expect(mockLocalStorageRemove).toHaveBeenCalledWith("user");
    });

    it("preserves the app session when an external service returns 401", async () => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      const retryClient = { request: vi.fn() };
      const interceptor = createAuthInterceptor({ retryClient, shouldAttachAuth: () => false });
      const requestConfig = { url: "https://external.example.com/data", headers: {} } as InternalAxiosRequestConfig;

      await expect(interceptor.responseError(createMockAxiosError(401, {}, requestConfig))).rejects.toMatchObject({ status: 401, metadata: {} });
      expect(mockGetAccessToken).not.toHaveBeenCalled();
      expect(retryClient.request).not.toHaveBeenCalled();
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("preserves a failed retry's network error without invalidating the session", async () => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      mockGetAccessToken.mockResolvedValue("renewed-token");
      const networkError = new NetworkError("Network request failed");
      const retryClient = { request: vi.fn().mockRejectedValue(networkError) };
      const interceptor = createAuthInterceptor({ retryClient });
      const requestConfig = { url: apiPath("/data"), headers: {} } as InternalAxiosRequestConfig;

      await expect(interceptor.responseError(createMockAxiosError(401, {}, requestConfig))).rejects.toBe(networkError);
      expect(retryClient.request).toHaveBeenCalledOnce();
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("maps a 401 without request configuration without clearing the session", async () => {
      const { createAuthInterceptor } = await import("@/shared/api/client/interceptors/authInterceptor");
      const interceptor = createAuthInterceptor({ retryClient: { request: vi.fn() } });
      const error = createMockAxiosError(401, {});
      error.config = undefined;

      await expect(interceptor.responseError(error)).rejects.toMatchObject({ status: 401, metadata: {} });
      expect(mockGetAccessToken).not.toHaveBeenCalled();
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("does not invalidate the session on 403 responses", async () => {
      const { createAuthInterceptor } =
        await import("@/shared/api/client/interceptors/authInterceptor");

      const interceptor = createAuthInterceptor({
        retryClient: { request: vi.fn() },
      });

      const requestConfig = {
        url: apiPath("/data"),
        headers: {} as InternalAxiosRequestConfig["headers"],
      } as InternalAxiosRequestConfig;

      const error = createMockAxiosError(
        403,
        { message: "Forbidden" },
        requestConfig,
      );

      await expect(interceptor.responseError(error)).rejects.toBeInstanceOf(
        ApiError,
      );
      expect(mockDispatchEvent).not.toHaveBeenCalled();
      expect(mockLocalStorageRemove).not.toHaveBeenCalled();
    });
  });

  describe("createErrorInterceptor", () => {
    it("maps HTTP errors to ApiError", async () => {
      const { createErrorInterceptor } =
        await import("@/shared/api/client/interceptors/errorInterceptor");

      const interceptor = createErrorInterceptor();
      const error = createMockAxiosError(404, { message: "Not found" });

      await expect(interceptor.responseError(error)).rejects.toBeInstanceOf(
        ApiError,
      );
    });

    it("maps network errors to NetworkError", async () => {
      const { createErrorInterceptor } =
        await import("@/shared/api/client/interceptors/errorInterceptor");

      const interceptor = createErrorInterceptor();
      const error = createMockNetworkError("Network Error");

      await expect(interceptor.responseError(error)).rejects.toBeInstanceOf(
        NetworkError,
      );
    });

    it("passes non-axios errors through unchanged", async () => {
      const { createErrorInterceptor } =
        await import("@/shared/api/client/interceptors/errorInterceptor");

      const interceptor = createErrorInterceptor();
      const error = new Error("Something went wrong");

      await expect(interceptor.responseError(error)).rejects.toBe(error);
    });
  });

  describe("client factories", () => {
    it.each(["https://external.example.com/data", "//external.example.com/data"])("keeps foreign 401 responses outside Sonic session recovery: %s", async (url) => {
      const { createClient } = await import("@/shared/api/client/createClient");
      mockGetAccessToken.mockResolvedValue("sonic-token");
      const client = createClient();
      const requests: Array<InternalAxiosRequestConfig> = [];
      client.defaults.adapter = (request) => {
        requests.push(request);
        return Promise.reject(createMockAxiosError(401, {}, request));
      };
      await expect(client.get(url)).rejects.toMatchObject({ status: 401 });
      expect(requests).toHaveLength(1);
      expect(requests[0].headers.Authorization).toBeUndefined();
      expect(mockGetAccessToken).not.toHaveBeenCalled();
      expect(mockDispatchEvent).not.toHaveBeenCalled();
    });

    it("exports interceptor factories from the barrel", async () => {
      const interceptors = await import("@/shared/api/client/interceptors");

      expect(typeof interceptors.createAuthInterceptor).toBe("function");
      expect(typeof interceptors.createErrorInterceptor).toBe("function");
    });

    it("creates configured axios clients", async () => {
      const { createClient } = await import("@/shared/api/client/createClient");

      const client = createClient({
        baseURL: "https://api.example.com",
        timeout: 5000,
      });

      expect(client.defaults.baseURL).toBe("https://api.example.com");
      expect(client.defaults.timeout).toBe(5000);
      expect(client.defaults.withCredentials).toBe(true);
      expect(client.defaults.headers["Content-Type"]).toBe("application/json");
      expect(client.interceptors.response).toBeDefined();
    });

    it("exports both shared axios clients", async () => {
      const { directBackendClient, httpClient } =
        await import("@/shared/api/client/httpClient");

      expect(httpClient).toBeDefined();
      expect(directBackendClient).toBeDefined();
      expect(httpClient.defaults.withCredentials).toBe(true);
      expect(directBackendClient.defaults.withCredentials).toBe(true);
      expect(httpClient.interceptors.response).toBeDefined();
      expect(directBackendClient.interceptors.response).toBeDefined();
    });
  });
});

function createMockAxiosError(
  status: number,
  data: Record<string, unknown>,
  config?: InternalAxiosRequestConfig,
): AxiosError {
  const error = new Error(`Request failed with status ${status}`) as AxiosError;
  error.isAxiosError = true;
  error.name = "AxiosError";
  error.response = {
    status,
    statusText: getStatusText(status),
    data,
    headers: {},
    config: config ?? ({} as InternalAxiosRequestConfig),
  };
  error.config = config ?? ({} as InternalAxiosRequestConfig);
  return error;
}

function createMockNetworkError(message: string): AxiosError {
  const error = new Error(message) as AxiosError;
  error.isAxiosError = true;
  error.name = "AxiosError";
  error.code = "ERR_NETWORK";
  error.config = {} as InternalAxiosRequestConfig;
  return error;
}

function getStatusText(status: number): string {
  const statusTexts: Record<number, string> = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
  };

  return statusTexts[status] ?? "Unknown";
}

declare module "axios" {
  interface InternalAxiosRequestConfig {
    _retry?: boolean;
  }
}
