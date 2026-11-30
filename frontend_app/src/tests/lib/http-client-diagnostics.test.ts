import { beforeEach, describe, expect, it, vi } from "vitest";
import { AxiosError, AxiosHeaders, CanceledError } from "axios";
import type { AxiosAdapter, InternalAxiosRequestConfig } from "axios";
import { captureException } from "@/lib/telemetry";
import {
  directBackendClient,
  httpClient,
} from "@/shared/api/client/httpClient";

vi.mock("@/lib/telemetry", () => ({
  captureException: vi.fn(),
  newActionId: () => "test",
}));
vi.mock("@/shared/api/client/interceptors/authInterceptor", () => ({
  createAuthInterceptor: () => ({
    request: (config: InternalAxiosRequestConfig) => config,
    responseError: (error: unknown) => Promise.reject(error),
  }),
}));

describe("HTTP diagnostic forwarding", () => {
  beforeEach(() => vi.clearAllMocks());

  it.each([httpClient, directBackendClient])(
    "forwards unexpected 401 for scoped exception classification",
    async (client) => {
      const adapter: AxiosAdapter = (config) =>
        Promise.reject(
          new AxiosError("private", "ERR_BAD_REQUEST", config, undefined, {
            status: 401,
            statusText: "Unauthorized",
            config,
            data: null,
            headers: new AxiosHeaders(),
          }),
        );
      await expect(
        client.get("/api/v1/auth/me", { adapter }),
      ).rejects.toMatchObject({ response: { status: 401 } });
      expect(captureException).toHaveBeenCalledOnce();
    },
  );

  it("continues to omit cancelled HTTP requests", async () => {
    const adapter: AxiosAdapter = () => Promise.reject(new CanceledError());
    await expect(
      httpClient.get("/api/v1/auth/me", { adapter }),
    ).rejects.toBeInstanceOf(CanceledError);
    expect(captureException).not.toHaveBeenCalled();
  });
});
