import {
  BrowserAuthError,
  InteractionRequiredAuthError,
} from "@azure/msal-browser";
import { RestError } from "@azure/storage-blob";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NetworkError } from "@/lib/errors/NetworkError";
import { ApiError } from "@/lib/errors/ApiError";

const { trackException, trackPageView, traceCtx } = vi.hoisted(() => ({
  trackException: vi.fn(),
  trackPageView: vi.fn(),
  traceCtx: { traceId: "initial-trace-id", spanId: "initial-span-id", pageName: "/login" },
}));

vi.mock("@/config/runtime-config", () => ({
  getRuntimeConfig: () => ({
    telemetry: { diagnosticsEnabled: true, connectionString: "test" },
  }),
}));
vi.mock("@microsoft/applicationinsights-web", () => ({
  ApplicationInsights: class {
    trackException = trackException;
    trackPageView = trackPageView;
    getTraceCtx = () => traceCtx;
    addTelemetryInitializer() {}
    loadAppInsights() {}
    addDependencyInitializer() {}
    core = { getNotifyMgr: () => ({ addNotificationListener() {} }) };
  },
}));

describe("authentication exception capture", () => {
  beforeEach(() => {
    // Each case needs a fresh SDK-loading queue and enabled telemetry state.
    vi.resetModules();
    trackException.mockClear();
    trackPageView.mockClear();
    traceCtx.traceId = "initial-trace-id";
    traceCtx.spanId = "initial-span-id";
    traceCtx.pageName = "/login";
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
    vi.spyOn(window, "addEventListener").mockImplementation(() => {});
  });
  afterEach(() => vi.restoreAllMocks());

  it.each([false, true])(
    "retains browser reason, source and original frame through SDK loading (loaded: %s)",
    async (loaded) => {
      const telemetry = await import("@/lib/telemetry");
      telemetry.initializeTelemetry();
      if (loaded) await vi.dynamicImportSettled();
      const error = new TypeError(
        "Failed to fetch dynamically imported module: https://private.example/file?token=secret",
      );
      error.stack = `privateFunction@${location.origin}/assets/app.js?token=secret:7:42`;
      telemetry.captureException(error, {}, { source: "module_preload" });
      await vi.dynamicImportSettled();
      expect(trackException).toHaveBeenCalledOnce();
      const captured = trackException.mock.calls[0][0];
      expect(captured.properties).toMatchObject({
        error_reason: "module_load_failed",
        error_source: "module_preload",
        error_stack: "original",
      });
      expect(captured.exception.stack).toContain("/assets/app.js:7:42");
      expect(captured.properties.page_instance_id).toMatch(/^[\da-f-]{36}$/);
      expect(JSON.stringify(captured)).not.toMatch(/private|secret/);
    },
  );

  it.each([false, true])(
    "keeps safe Storage code/status while removing SDK request details (loaded: %s)",
    async (loaded) => {
      const telemetry = await import("@/lib/telemetry");
      telemetry.initializeTelemetry();
      if (loaded) await vi.dynamicImportSettled();
      const original = new RestError(
        "private@example.org https://storage.test/private?sig=secret",
        {
          code: "AuthorizationPermissionMismatch",
          statusCode: 403,
        },
      );
      telemetry.captureException(new Error("private", { cause: original }));
      await vi.dynamicImportSettled();
      expect(trackException).toHaveBeenCalledOnce();
      expect(trackException.mock.calls[0][0].properties).toMatchObject({
        error_code: "AuthorizationPermissionMismatch",
        error_status: 403,
      });
      expect(JSON.stringify(trackException.mock.calls)).not.toMatch(
        /private|secret|storage.test/,
      );
    },
  );

  it("keeps unknown Storage failures visible without exporting arbitrary codes", async () => {
    const telemetry = await import("@/lib/telemetry");
    telemetry.initializeTelemetry();
    telemetry.captureException(
      new RestError("private", {
        code: "private@example.org",
        statusCode: 503,
      }),
    );
    telemetry.captureException(
      new RestError("private", { code: RestError.REQUEST_SEND_ERROR }),
    );
    await vi.dynamicImportSettled();
    expect(trackException).toHaveBeenCalledTimes(2);
    expect(trackException.mock.calls[0][0].properties).toMatchObject({
      error_type: "RestError",
      error_status: 503,
    });
    expect(
      trackException.mock.calls[0][0].properties.error_code,
    ).toBeUndefined();
    expect(trackException.mock.calls[1][0].properties.error_code).toBe(
      "REQUEST_SEND_ERROR",
    );
    expect(JSON.stringify(trackException.mock.calls)).not.toContain("private");
  });

  it.each([false, true])(
    "keeps safe MSAL reason through network wrapping (SDK loaded: %s)",
    async (loaded) => {
      const telemetry = await import("@/lib/telemetry");
      telemetry.initializeTelemetry();
      if (loaded) await vi.dynamicImportSettled();
      const original = new BrowserAuthError(
        "no_network_connectivity",
        "private@example.org token=secret",
      );
      telemetry.captureException(
        new NetworkError("private@example.org", { cause: original }),
      );
      await vi.dynamicImportSettled();
      expect(trackException).toHaveBeenCalledOnce();
      const captured = trackException.mock.calls[0][0];
      expect(captured.properties).toMatchObject({
        error_type: "NetworkError",
        error_code: "no_network_connectivity",
      });
      expect(captured.exception.message).toBe("NetworkError");
      expect(captured.exception.cause).toBeUndefined();
      expect(JSON.stringify(captured)).not.toMatch(/private|secret/);
    },
  );

  it("omits confirmed session invalidation and interaction required, retaining unexpected 401", async () => {
    const telemetry = await import("@/lib/telemetry");
    telemetry.initializeTelemetry();
    telemetry.captureException(
      new ApiError("expired", {
        status: 401,
        metadata: { authSessionInvalidated: true },
      }),
    );
    telemetry.captureException(
      new InteractionRequiredAuthError(
        "consent_required",
        "Consent is required",
      ),
    );
    telemetry.captureException(
      Object.assign(new Error("sign in"), {
        name: "AuthInteractionRequiredError",
      }),
    );
    telemetry.captureException(new ApiError("unexpected", { status: 401 }));
    await vi.dynamicImportSettled();
    expect(trackException).toHaveBeenCalledOnce();
    expect(trackException.mock.calls[0][0].properties.error_type).toBe(
      "ApiError",
    );
  });

  it("keeps timeout and cache errors diagnostic without exporting unknown codes", async () => {
    const telemetry = await import("@/lib/telemetry");
    telemetry.initializeTelemetry();
    for (const code of [
      "timed_out",
      "database_unavailable",
      "private@example.org",
    ]) {
      telemetry.captureException(new BrowserAuthError(code, "Bearer secret"));
    }
    await vi.dynamicImportSettled();
    expect(trackException).toHaveBeenCalledTimes(3);
    expect(
      trackException.mock.calls.map(
        ([captured]) => captured.properties.error_code,
      ),
    ).toEqual(["timed_out", "database_unavailable", undefined]);
    expect(JSON.stringify(trackException.mock.calls)).not.toMatch(
      /private|secret/,
    );
  });

  it("bounds cyclic causes and does not suppress errors with misleading session metadata", async () => {
    const telemetry = await import("@/lib/telemetry");
    telemetry.initializeTelemetry();
    const cycle = new Error("private");
    cycle.cause = cycle;
    telemetry.captureException(cycle);
    telemetry.captureException(
      new ApiError("server", {
        status: 503,
        metadata: { authSessionInvalidated: true },
      }),
    );
    telemetry.captureException(
      new ApiError("denied", {
        status: 401,
        metadata: { authSessionInvalidated: "true" },
      }),
    );
    await vi.dynamicImportSettled();
    expect(trackException).toHaveBeenCalledTimes(3);
  });

  it("rotates trace context and pageName across SPA route navigations", async () => {
    const telemetry = await import("@/lib/telemetry");
    telemetry.initializeTelemetry();
    await vi.dynamicImportSettled();

    telemetry.trackNavigation("/login");
    const loginTraceId = traceCtx.traceId;
    expect(traceCtx.pageName).toBe("/login");
    expect(loginTraceId).toMatch(/^[\da-f]{32}$/);

    // Repeated navigation to the same route keeps the current trace.
    telemetry.trackNavigation("/login");
    expect(traceCtx.traceId).toBe(loginTraceId);

    telemetry.trackNavigation("/audio-recordings/46bfed41-1b52-53a1-aacb-f597a514c23d");
    expect(traceCtx.pageName).toBe("/audio-recordings/[id]");
    expect(traceCtx.traceId).toMatch(/^[\da-f]{32}$/);
    expect(traceCtx.traceId).not.toBe(loginTraceId);
    expect(traceCtx.spanId).toMatch(/^[\da-f]{16}$/);
    expect(trackPageView).toHaveBeenLastCalledWith({
      name: "/audio-recordings/[id]",
      uri: `${window.location.origin}/audio-recordings/[id]`,
      properties: {
        navigation_trace_id: traceCtx.traceId,
        navigation_span_id: traceCtx.spanId,
      },
    });
  });

  it("suppresses expected offline connectivity and offline MSAL timeout exceptions", async () => {
    const telemetry = await import("@/lib/telemetry");
    telemetry.initializeTelemetry();
    await vi.dynamicImportSettled();

    telemetry.captureException(new NetworkError("offline", { isOffline: true }));

    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    telemetry.captureException(new NetworkError("offline fetch"));
    telemetry.captureException(new BrowserAuthError("timed_out", "silent timeout"));
    // Non-network errors while offline must still be captured.
    telemetry.captureException(new TypeError("Cannot read properties of null"));

    expect(trackException).toHaveBeenCalledOnce();
    expect(trackException.mock.calls[0][0].properties.error_type).toBe("TypeError");
  });
});
