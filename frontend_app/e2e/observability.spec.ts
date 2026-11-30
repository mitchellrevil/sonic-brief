import { gunzipSync } from "node:zlib";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

async function flushTelemetry(page: Page) {
  // Exercise the real SDK transport through the production reload flush hook.
  // Keep native timers here: uncaught errors and rejected promises must reach
  // the browser's own handlers. Scheduled export is covered by the outage test.
  await page.evaluate(async () => {
    const path = "/src/lib/telemetry.ts";
    (await import(path)).recordBrowserLifecycle("worker_reload_requested");
  });
}

test("browser SDK transports redacted feature events and correlates only Sonic origins", async ({
  page,
}) => {
  const requests: Array<{
    url: string;
    headers: Partial<Record<string, string>>;
  }> = [];
  const envelopes: Array<any> = [];
  const errors: Array<string> = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error" || message.type() === "warning")
      errors.push(message.text());
  });
  await page.route("**/__observability-harness", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: "<!doctype html><html><body>Telemetry acceptance harness</body></html>",
    }),
  );
  await page.route("https://telemetry.sonic.test/**", async (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataBuffer();
      const isGzip = body?.[0] === 0x1f && body[1] === 0x8b;
      const payload =
        (isGzip ? gunzipSync(body) : body)?.toString("utf8") ?? "";
      for (const line of payload.split("\n").filter(Boolean)) {
        const data = JSON.parse(line);
        envelopes.push(...(Array.isArray(data) ? data : [data]));
      }
    }
    await route.fulfill({
      status: 200,
      headers: {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "*",
      },
      body: "{}",
    });
  });
  for (const origin of [
    "https://api.sonic.test",
    "https://graph.microsoft.com",
    "https://login.microsoftonline.com",
    "https://storage.blob.core.windows.net",
  ]) {
    await page.route(`${origin}/**`, async (route) => {
      requests.push({
        url: route.request().url(),
        headers: await route.request().allHeaders(),
      });
      await route.fulfill({
        status: 200,
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Allow-Headers": "*",
        },
        contentType: "application/json",
        body: "{}",
      });
    });
  }
  await page.goto("/__observability-harness");
  await page.evaluate(async () => {
    window.__SONIC_BRIEF_CONFIG__ = {
      telemetry: {
        connectionString:
          "InstrumentationKey=11111111-1111-1111-1111-111111111111;IngestionEndpoint=https://telemetry.sonic.test",
        adoptionEnabled: true,
        diagnosticsEnabled: true,
        release: "browser-acceptance",
        environment: "test",
        apiOrigins: ["https://api.sonic.test"],
      },
    };
    const modulePath = "/src/lib/telemetry.ts";
    const telemetry = await import(modulePath);
    telemetry.initializeTelemetry();
    telemetry.setTelemetryUser(
      "entra_11111111-1111-4111-8111-111111111111_22222222-2222-2222-2222-222222222222",
    );
  });
  await expect
    .poll(
      async () => {
        await page.evaluate(() => fetch("https://api.sonic.test/api/v1/jobs"));
        return requests.some(
          (request) =>
            request.url.includes("api.sonic.test") &&
            request.headers.traceparent,
        );
      },
      { timeout: 15000, message: JSON.stringify(errors) },
    )
    .toBeTruthy();
  await page.evaluate(async () => {
    const modulePath = "/src/lib/telemetry.ts";
    const telemetry = await import(modulePath);
    const actionId = telemetry.newActionId();
    telemetry.exposeFeature("analysis_edit");
    telemetry.featureEvent(
      "analysis_edit",
      "attempted",
      { job_id: "33333333-3333-3333-3333-333333333333" },
      actionId,
    );
    telemetry.captureException(new Error("private@example.org token=secret"));
    window.setTimeout(() => {
      throw new TypeError("private@example.org token=secret");
    }, 0);
    void Promise.reject(new RangeError("private@example.org token=secret"));
    const moduleError = new TypeError(
      "Failed to fetch dynamically imported module: https://private.example/file?token=secret",
    );
    moduleError.stack = undefined;
    window.dispatchEvent(
      Object.assign(new Event("vite:preloadError"), { payload: moduleError }),
    );
    void Promise.reject(moduleError);
    const locationError = new ReferenceError(
      "private@example.org token=secret",
    );
    locationError.stack = undefined;
    window.dispatchEvent(
      new ErrorEvent("error", {
        error: locationError,
        filename: `${location.origin}/assets/app.js?token=secret`,
        lineno: 7,
        colno: 42,
      }),
    );
    telemetry.recordBrowserLifecycle("worker_reload_requested");
    telemetry.trackNavigation(
      "/audio-recordings/private@example.org?token=secret",
    );
    for (const url of [
      "https://graph.microsoft.com/v1.0/me",
      "https://login.microsoftonline.com/tenant/token",
      "https://storage.blob.core.windows.net/private.wav?sig=secret",
    ])
      await fetch(url);
  });
  for (const request of requests.filter(
    (item) =>
      !item.url.includes("api.sonic.test") &&
      item.headers["access-control-request-method"] === undefined,
  )) {
    expect(request.headers.traceparent).toBeUndefined();
    expect(request.headers.tracestate).toBeUndefined();
  }
  await expect
    .poll(
      async () => {
        await flushTelemetry(page);
        return envelopes.filter((item) => item.data?.baseType === "EventData").length;
      },
      { timeout: 5000 },
    )
    .toBeGreaterThanOrEqual(2);
  for (const envelope of envelopes) {
    if (JSON.stringify(envelope).includes("private@example.org")) {
      const paths: Array<string> = [];
      const inspect = (value: unknown, path: string) => {
        if (typeof value === "string" && value.includes("private@example.org"))
          paths.push(path);
        if (value && typeof value === "object")
          for (const [key, child] of Object.entries(value))
            inspect(child, `${path}.${key}`);
      };
      inspect(envelope, "envelope");
      expect(paths, "Private data must never leave the SDK").toEqual([]);
    }
  }
  expect(JSON.stringify(envelopes)).not.toContain("secret");
  const feature = envelopes.find(
    (item) => item.data?.baseData?.name === "sonic.feature_usage.v1",
  );
  expect(feature.tags["ai.cloud.role"]).toBe("sonic-browser");
  expect(feature.data.baseData.properties.user_id).toBe(
    "entra_11111111-1111-4111-8111-111111111111_22222222-2222-2222-2222-222222222222",
  );
  expect(feature.data.baseData.properties.schema_version).toBe("1");
  expect(
    envelopes.some(
      (item) =>
        item.data?.baseType === "RemoteDependencyData" &&
        item.data.baseData.target === "api.sonic.test",
    ),
  ).toBe(true);
  await expect
    .poll(
      async () => {
        await flushTelemetry(page);
        return envelopes.some((item) => item.data?.baseType === "ExceptionData");
      },
      { timeout: 5000 },
    )
    .toBe(true);
  await expect
    .poll(
      async () => {
        await flushTelemetry(page);
        return envelopes.filter((item) => item.data?.baseType === "ExceptionData").length;
      },
      { timeout: 5000 },
    )
    .toBeGreaterThanOrEqual(5);
  const exceptionTypes = envelopes
    .filter((item) => item.data?.baseType === "ExceptionData")
    .flatMap((item) =>
      item.data.baseData.exceptions.map((error: any) => error.typeName),
    );
  expect(exceptionTypes).toContain("TypeError");
  expect(exceptionTypes).toContain("RangeError");
  expect(exceptionTypes.filter((type) => type === "TypeError")).toHaveLength(2);
  expect(exceptionTypes.filter((type) => type === "RangeError")).toHaveLength(
    1,
  );
  const moduleFailure = envelopes.find(
    (item) =>
      item.data?.baseData?.properties?.error_reason === "module_load_failed",
  );
  expect(moduleFailure.data.baseData.properties).toMatchObject({
    error_stack: "unavailable",
    error_source: "module_preload",
  });
  const locatedFailure = envelopes.find(
    (item) => item.data?.baseData?.properties?.error_stack === "event_location",
  );
  expect(
    locatedFailure.data.baseData.exceptions[0].parsedStack[0].assembly,
  ).toContain("/assets/app.js:7:42");
  const reload = envelopes.find(
    (item) =>
      item.data?.baseData?.properties?.lifecycle_event ===
      "worker_reload_requested",
  );
  expect(reload.data.baseData.name).toBe("sonic.browser_lifecycle.v1");
  expect(reload.data.baseData.properties.page_instance_id).toBe(
    moduleFailure.data.baseData.properties.page_instance_id,
  );
  await page.evaluate(async () => {
    const modulePath = "/src/lib/telemetry.ts";
    const telemetry = await import(modulePath);
    telemetry.setTelemetryUser("user_1720000000000");
    telemetry.exposeFeature("submission", {
      template_id: "subcategory_1720000000000_11111111111141118111111111111111",
    });
    telemetry.exposeFeature("submission", {
      template_id: "subcategory_1720000000000_Private meeting name",
    });
    for (const job_id of [
      "55555555-5555-4555-8555-555555555555",
      "66666666-6666-4666-8666-666666666666",
      "66666666-6666-4666-8666-666666666666",
    ])
      telemetry.exposeFeature("reprocessing", { job_id });
  });
  await expect
    .poll(
      async () => {
        await flushTelemetry(page);
        return envelopes.some(
          (item) =>
            item.data?.baseType === "EventData" &&
            item.data.baseData.properties.user_id === "user_1720000000000" &&
            item.data.baseData.properties.template_id ===
              "subcategory_1720000000000_11111111111141118111111111111111",
        );
      },
      { timeout: 5000 },
    )
    .toBe(true);
  await expect
    .poll(
      async () => {
        await flushTelemetry(page);
        return envelopes.some((item) =>
          item.data?.baseData?.properties?.template_id?.startsWith(
            "template_sha256_",
          ),
        );
      },
      { timeout: 5000 },
    )
    .toBe(true);
  expect(
    envelopes.some(
      (item) =>
        item.data?.baseData?.properties?.template_id ===
        "template_sha256_76a3426874d3031406bd8f4391045ad5842faf8aa63716dbbd6eef0ba6c27e2c",
    ),
  ).toBe(true);
  expect(JSON.stringify(envelopes)).not.toContain("Private meeting name");
  const jobExposures = envelopes.filter(
    (item) =>
      item.data?.baseType === "EventData" &&
      item.data.baseData.properties.feature === "reprocessing",
  );
  expect(jobExposures).toHaveLength(2);
  expect(
    new Set(jobExposures.map((item) => item.data.baseData.properties.job_id))
      .size,
  ).toBe(2);
  expect(JSON.stringify(envelopes)).not.toContain("private@example.org");
  expect(JSON.stringify(envelopes)).not.toContain("secret");
  // A real document reload creates a new SDK session. Correlation must survive
  // that boundary without relying on an authenticated user or telemetry cookie.
  const previousPage = moduleFailure.data.baseData.properties.page_instance_id;
  await page.reload();
  await page.evaluate(async () => {
    window.__SONIC_BRIEF_CONFIG__ = {
      telemetry: {
        connectionString:
          "InstrumentationKey=11111111-1111-1111-1111-111111111111;IngestionEndpoint=https://telemetry.sonic.test",
        diagnosticsEnabled: true,
      },
    };
    const modulePath = "/src/lib/telemetry.ts";
    const telemetry = await import(modulePath);
    telemetry.initializeTelemetry();
    telemetry.recordBrowserLifecycle("manual_reload_requested");
  });
  await expect
    .poll(() =>
      envelopes.some((item) => {
        const properties = item.data?.baseData?.properties;
        return (
          properties?.previous_page_instance_id === previousPage &&
          properties?.page_instance_id !== previousPage &&
          properties?.navigation_type === "reload"
        );
      }),
    )
    .toBe(true);
});

test("SDK ingestion outages and saturated buffers leave browser actions usable", async ({
  page,
}) => {
  await page.clock.install();
  let failedExports = 0;
  await page.route("**/__observability-outage", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: "<!doctype html><html><body><button id='action'>Continue</button></body></html>",
    }),
  );
  await page.route("https://telemetry.sonic.test/**", async (route) => {
    await route.abort("failed");
    if (route.request().method() === "POST") failedExports++;
  });
  await page.route("https://api.sonic.test/**", (route) =>
    route.fulfill({
      status: 200,
      headers: {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "*",
      },
      contentType: "application/json",
      body: '{"accepted":true}',
    }),
  );
  await page.goto("/__observability-outage");
  await page.evaluate(async () => {
    window.__SONIC_BRIEF_CONFIG__ = {
      telemetry: {
        connectionString:
          "InstrumentationKey=11111111-1111-1111-1111-111111111111;IngestionEndpoint=https://telemetry.sonic.test",
        adoptionEnabled: true,
        diagnosticsEnabled: true,
        apiOrigins: ["https://api.sonic.test"],
        environment: "test",
        release: "outage-acceptance",
      },
    };
    const modulePath = "/src/lib/telemetry.ts";
    const telemetry = await import(modulePath);
    telemetry.initializeTelemetry();
    telemetry.setTelemetryUser("22222222-2222-2222-2222-222222222222");
    for (let index = 0; index < 1000; index++)
      telemetry.featureEvent("analysis_open", "succeeded");
    document.getElementById("action")!.addEventListener("click", () => {
      document.body.dataset.action = "completed";
    });
    const response = await fetch("https://api.sonic.test/api/v1/jobs");
    document.body.dataset.response = String(response.status);
  });
  await page.click("#action");
  await expect(page.locator("body")).toHaveAttribute(
    "data-action",
    "completed",
  );
  await expect(page.locator("body")).toHaveAttribute("data-response", "200");
  // Exercise the real SDK's scheduled export and prove the transport failed.
  await expect
    .poll(async () => {
      await page.clock.fastForward(15_000);
      return failedExports;
    })
    .toBeGreaterThan(0);
  await page.evaluate(async () => {
    const modulePath = "/src/lib/telemetry.ts";
    const telemetry = await import(modulePath);
    for (let index = 0; index < 1000; index++)
      telemetry.featureEvent("analysis_open", "succeeded");
    const response = await fetch("https://api.sonic.test/api/v1/jobs");
    document.body.dataset.response = String(response.status);
  });
  await expect(page.locator("body")).toHaveAttribute("data-response", "200");
});
