import { describe, expect, it } from "vitest";
import type { ITelemetryItem } from "@microsoft/applicationinsights-web";
import {
  browserExceptionStack,
  browserFailureReason,
  safeBrowserDiagnostic,
} from "@/lib/browser-diagnostics";
import { sanitizeTelemetry } from "@/lib/telemetry";

describe("safe browser failure diagnostics", () => {
  it.each([
    [
      "Failed to fetch dynamically imported module: https://private.test/name?sig=secret",
      "module_load_failed",
    ],
    ["Importing a module script failed.", "module_load_failed"],
    ["Loading chunk 123 failed. (private@example.org)", "module_load_failed"],
    ["Failed to fetch", "network_request_failed"],
    ["Load failed", "network_request_failed"],
    [
      "Cannot read properties of null (reading 'private@example.org')",
      "null_property",
    ],
    [
      "Cannot read properties of undefined (reading 'secret')",
      "undefined_property",
    ],
    ["private@example.org is not a function", "not_callable"],
    ["private is not iterable", "not_iterable"],
    ["private@example.org token=secret", "other"],
  ])("classifies %s without retaining its text", (message, expected) => {
    expect(browserFailureReason(new TypeError(message))).toBe(expected);
  });

  it.each([
    "TypeError: private@example.org\n    at secret (%URL%:7:42)",
    "secret@%URL%:7:42",
    "@%URL%:7:42",
  ])("retains V8, Firefox and Safari code positions", (stack) => {
    const error = new TypeError("private@example.org");
    error.stack = stack.replace(
      "%URL%",
      `${location.origin}/assets/app-Ab12.js?sig=secret`,
    );
    const result = browserExceptionStack(error);
    expect(result.error_stack).toBe("original");
    expect(result.stack).toContain("/assets/app-Ab12.js:7:42");
    expect(result.stack).not.toMatch(/private|secret|sig=/);
  });

  it("uses ErrorEvent source position when no stack is available", () => {
    const error = new TypeError("private");
    error.stack = undefined;
    expect(
      browserExceptionStack(error, {
        filename: `${location.origin}/assets/app.js?sig=secret`,
        line: 3,
        column: 21,
      }),
    ).toEqual({
      error_stack: "event_location",
      stack: `TypeError\nat [function] (${location.origin}/assets/app.js:3:21)`,
    });
    expect(browserExceptionStack(error).error_stack).toBe("unavailable");
  });

  it("drops extension and arbitrary source locations and invalid positions", () => {
    const error = new TypeError("private");
    error.stack =
      "at secret (chrome-extension://private/app.js:1:2)\nsecret@https://private.test/assets/app.js:1:2";
    for (const filename of [
      "/private.wav?sig=secret",
      "https://private.test/assets/app.js",
      "chrome-extension://private/app.js",
    ]) {
      expect(
        browserExceptionStack(error, { filename, line: 1, column: 2 })
          .error_stack,
      ).toBe("unavailable");
    }
    expect(
      browserExceptionStack(error, {
        filename: "/assets/app.js",
        line: -1,
        column: 0,
      }).error_stack,
    ).toBe("unavailable");
  });

  it("validates context at the actual export boundary", () => {
    const item: ITelemetryItem = {
      name: "exception",
      baseType: "ExceptionData",
      baseData: {
        exceptions: [{ typeName: "TypeError", message: "private@example.org" }],
        properties: {
          error_reason: "module_load_failed",
          error_source: "window_error",
          error_stack: "unavailable",
          page_path: "/audio-recordings/private@example.org?sig=secret",
          page_instance_id: "11111111-1111-4111-8111-111111111111",
          previous_page_instance_id: "private@example.org",
          script_release: "53f02583",
          navigation_type: "reload",
          online_state: "online",
          visibility_state: "visible",
          worker_controlled: "yes",
          lifecycle_event: "worker_reload_requested",
          last_lifecycle_event: "worker_controller_changed",
          last_lifecycle_age_ms: 42,
        },
      },
    };
    sanitizeTelemetry(item);
    expect(item.baseData?.properties).toMatchObject({
      error_reason: "module_load_failed",
      page_path: "/audio-recordings/[id]",
      navigation_type: "reload",
      lifecycle_event: "worker_reload_requested",
      script_release: "53f02583",
    });
    expect(JSON.stringify(item)).not.toMatch(/private|secret/);
    expect(safeBrowserDiagnostic("error_reason", "private")).toBeUndefined();
    expect(safeBrowserDiagnostic("page_age_ms", Infinity)).toBeUndefined();
    expect(
      safeBrowserDiagnostic("script_release", "private@example.org"),
    ).toBeUndefined();
  });
});
