import { describe, expect, it } from "vitest";
import type { ITelemetryItem } from "@microsoft/applicationinsights-web";
import { safePath, sanitizeTelemetry } from "@/lib/telemetry";

describe("telemetry export privacy", () => {
  it.each(["PageviewData", "PageviewPerformanceData"])(
    "uses the original navigation context for deferred %s exports",
    (baseType) => {
      const traceId = "1".repeat(32);
      const spanId = "2".repeat(16);
      const item: ITelemetryItem = {
        name: "page view",
        baseType,
        baseData: { uri: window.location.origin + "/login?ticket=private" },
        data: { navigation_trace_id: traceId, navigation_span_id: spanId },
        ext: { trace: { traceID: "3".repeat(32), name: "/files" } },
      };

      expect(sanitizeTelemetry(item)).toBe(true);
      expect(item.ext?.trace).toEqual({ traceID: traceId, parentID: spanId, name: "/login" });
      expect(item.data).toEqual({});
      expect(JSON.stringify(item)).not.toContain("private");
    },
  );

  it.each([NaN, Infinity, 99, 600, 403.5, "403", "private@example.org"])(
    "rejects invalid diagnostic status %s without suppressing the error",
    (status) => {
      const item: ITelemetryItem = {
        name: "exception",
        baseType: "ExceptionData",
        baseData: {
          exceptions: [{ typeName: "RestError", message: "private" }],
          properties: {
            error_status: status,
            error_code: "private@example.org",
          },
        },
      };
      expect(sanitizeTelemetry(item)).toBe(true);
      expect(item.baseData?.properties).toEqual({});
    },
  );

  it("retains only safe Storage codes and HTTP statuses at the export boundary", () => {
    const item: ITelemetryItem = {
      name: "exception",
      baseType: "ExceptionData",
      baseData: {
        exceptions: [{ typeName: "RestError", message: "private" }],
        properties: {
          error_status: 403,
          error_code: "AuthenticationFailed",
          request: "secret",
          response: "private",
        },
      },
    };
    expect(sanitizeTelemetry(item)).toBe(true);
    expect(item.baseData?.properties).toEqual({
      error_status: 403,
      error_code: "AuthenticationFailed",
    });
    expect(JSON.stringify(item)).not.toMatch(/private|secret/);
  });
  it("preserves generated password and template IDs without accepting names or arbitrary identifiers", () => {
    const item: ITelemetryItem = {
      name: "feature",
      baseType: "EventData",
      baseData: {
        properties: {
          user_id: "user_1720000000000",
          template_id:
            "subcategory_1720000000000_11111111111141118111111111111111",
          job_id: "user_1720000000000",
          email: "private@example.org",
        },
      },
    };
    sanitizeTelemetry(item);
    expect(item.baseData?.properties).toEqual({
      user_id: "user_1720000000000",
      template_id: "subcategory_1720000000000_11111111111141118111111111111111",
    });
  });
  it("retains canonical Entra user identities while keeping action IDs UUID-only", () => {
    const identity =
      "entra_11111111-1111-4111-8111-111111111111_22222222-2222-4222-8222-222222222222";
    const item: ITelemetryItem = {
      name: "feature",
      baseType: "EventData",
      baseData: {
        properties: {
          user_id: identity,
          action_id: identity,
          email: "private@example.org",
        },
      },
    };
    sanitizeTelemetry(item);
    expect(item.baseData?.properties).toEqual({ user_id: identity });
    const invalid: ITelemetryItem = {
      name: "feature",
      baseType: "EventData",
      baseData: { properties: { user_id: "private@example.org" } },
    };
    sanitizeTelemetry(invalid);
    expect(invalid.baseData?.properties).toEqual({});
  });
  it("redacts route identifiers, email path segments, filenames and queries", () => {
    expect(
      safePath("/api/v1/jobs/private@example.org/private.wav?sig=secret"),
    ).toBe("/api/v1/jobs/[id]/[id]");
    const dependency: ITelemetryItem = {
      name: "dependency",
      baseType: "RemoteDependencyData",
      baseData: {
        data: "https://storage.blob.core.windows.net/private.wav?sig=secret",
        target: "storage",
        responseCode: 500,
        properties: { chat_text: "private", authorization: "Bearer secret" },
      },
    };
    expect(sanitizeTelemetry(dependency)).toBe(true);
    expect(JSON.stringify(dependency)).not.toContain("private");
    expect(JSON.stringify(dependency)).not.toContain("secret");
  });

  it("retains authentication dependency records with private request data removed", () => {
    const dependency: ITelemetryItem = {
      name: "dependency",
      baseType: "RemoteDependencyData",
      baseData: {
        data: `${window.location.origin}/api/v1/auth/me?token=secret`,
        responseCode: 401,
        properties: { authorization: "Bearer secret" },
      },
    };
    expect(sanitizeTelemetry(dependency)).toBe(true);
    expect(dependency.baseData?.responseCode).toBe(401);
    expect(dependency.baseData?.name).toBe("HTTP /api/v1/auth/me");
    expect(JSON.stringify(dependency)).not.toContain("secret");
  });

  it.each(["AuthInteractionRequiredError", "InteractionRequiredAuthError"])(
    "omits expected %s exceptions at the export boundary",
    (typeName) => {
      expect(
        sanitizeTelemetry({
          name: "exception",
          baseType: "ExceptionData",
          baseData: {
            exceptions: [{ typeName, message: "private@example.org" }],
          },
        }),
      ).toBe(false);
    },
  );

  it.each(["timed_out", "no_network_connectivity", "database_unavailable"])(
    "retains bounded auth reason %s after removing raw messages",
    (code) => {
      const item: ITelemetryItem = {
        name: "exception",
        baseType: "ExceptionData",
        data: { errorMessage: "private@example.org", token: "secret" },
        baseData: {
          exceptions: [
            {
              typeName: "BrowserAuthError",
              message: "private@example.org secret",
            },
          ],
          properties: { error_code: code },
        },
      };
      expect(sanitizeTelemetry(item)).toBe(true);
      expect(item.baseData?.properties).toEqual({ error_code: code });
      expect(JSON.stringify(item)).not.toMatch(/private|secret/);
    },
  );

  it("rejects arbitrary auth reason codes at the export boundary", () => {
    const item: ITelemetryItem = {
      name: "exception",
      baseType: "ExceptionData",
      baseData: { properties: { error_code: "private@example.org secret" } },
    };
    expect(sanitizeTelemetry(item)).toBe(true);
    expect(item.baseData?.properties).toEqual({});
  });

  it("retains unexpected causes accompanying an interaction-required exception", () => {
    const item: ITelemetryItem = {
      name: "exception",
      baseType: "ExceptionData",
      baseData: {
        exceptions: [
          { typeName: "InteractionRequiredAuthError", message: "sign in" },
          { typeName: "BrowserAuthError", message: "secret" },
        ],
      },
    };
    expect(sanitizeTelemetry(item)).toBe(true);
    expect(item.baseData?.exceptions).toEqual([
      {
        typeName: "BrowserAuthError",
        message: "BrowserAuthError",
        stack: undefined,
      },
    ]);
  });

  it("keeps exception type and frames while removing messages and source text", () => {
    const item: ITelemetryItem = {
      name: "exception",
      baseType: "ExceptionData",
      data: { message: "private@example.org", url: "/private.wav?sig=secret" },
      baseData: {
        exceptions: [
          {
            typeName: "TypeError",
            message: "secret private@example.org",
            stack: "private",
            parsedStack: [
              {
                fileName: "https://sonic.example/assets/app.js?sig=secret",
                line: 7,
                assembly:
                  "at private (https://sonic.example/assets/app.js?sig=secret:7:42)",
              },
            ],
          },
        ],
      },
    };
    sanitizeTelemetry(item);
    expect(JSON.stringify(item)).not.toContain("secret");
    expect(JSON.stringify(item)).not.toContain("private");
    expect(item.baseData?.exceptions[0].parsedStack[0].line).toBe(7);
    expect(item.baseData?.exceptions[0].parsedStack[0].assembly).toContain(
      ":7:42",
    );
  });
});
