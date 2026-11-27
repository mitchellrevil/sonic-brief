import {
  isExpectedAuthError,
  isExpectedOfflineError,
  isInteractionRequiredType,
} from "./auth-diagnostics";
import {
  browserContext,
  browserExceptionStack,
  browserFailureReason,
  browserServiceWorker,
  noteBrowserLifecycle,
  safeBrowserDiagnostic,
} from "./browser-diagnostics";
import {
  failureDiagnostics,
  safeDiagnosticCode,
  safeDiagnosticStatus,
} from "./failure-diagnostics";
import type {
  BrowserErrorSource,
  BrowserLifecycleEvent,
  ErrorLocation,
} from "./browser-diagnostics";
import type {
  ApplicationInsights,
  ITelemetryItem,
} from "@microsoft/applicationinsights-web";
import { getRuntimeConfig } from "@/config/runtime-config";

export const features = [
  "recording_normal",
  "recording_hybrid",
  "system_audio",
  "voice_isolation",
  "submission",
  "processing",
  "analysis_edit",
  "speaker_edit",
  "reprocessing",
  "analysis_chat",
  "chat_patch",
  "analysis_open",
  "transcript_open",
  "analysis_copy",
  "transcript_copy",
  "analysis_download",
  "transcript_download",
  "sharing_create",
  "sharing_remove",
  "draft_resume",
  "offline_queue",
  "offline_sync",
  "teams_import",
  "pwa_install",
  "template_suggestion",
] as const;
export type Feature = (typeof features)[number];
export type Stage =
  | "exposed"
  | "attempted"
  | "succeeded"
  | "failed"
  | "cancelled";
export type FeatureDimensions = {
  availability?: "available" | "unavailable";
  job_id?: string;
  operation_id?: string;
  template_id?: string;
  source?: "recording" | "upload" | "teams";
  initiator?: "user" | "administrator_recovery";
  milestone?:
    | "requested"
    | "selected"
    | "started"
    | "completed"
    | "queued"
    | "accepted"
    | "saved"
    | "offered"
    | "approved"
    | "rejected"
    | "applied"
    | "initiated"
    | "resumed"
    | "captured";
};
type PendingEvent = {
  feature: Feature;
  stage: Stage;
  dimensions: FeatureDimensions;
  action_id: string;
  event_id: string;
  timestamp: string;
  user_id: string;
};
let sdk: ApplicationInsights | undefined;
let started = false;
let adoptionEnabled = false;
let diagnosticsEnabled = false;
let userId: string | undefined;
let dropped = 0;
const pending: Array<PendingEvent> = [];
const pendingExceptions: Array<{
  error: Error;
  properties: ExceptionProperties;
}> = [];
type ExceptionProperties = Record<string, string | number | undefined> & {
  error_type: string;
};
const pendingLifecycle: Array<Record<string, string | number | undefined>> = [];
let pendingNavigation: string | undefined;
let lastNavigatedPath: string | undefined;
const exposures = new Set<string>();
const uuidPattern =
  /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i;
const entraUserIdPattern =
  /^entra_[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}_[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i;
const isOpaqueUserId = (value: string): boolean =>
  uuidPattern.test(value) ||
  entraUserIdPattern.test(value) ||
  /^user_[0-9]{13}$/.test(value);
const isOpaqueTemplateId = (value: string): boolean =>
  uuidPattern.test(value) ||
  /^subcategory_[0-9]{13}(?:_[\da-f]{32})?$/i.test(value) ||
  /^template_sha256_[\da-f]{64}$/.test(value);

function isApprovedIdentifier(key: string, value: string): boolean {
  if (key === "user_id") return isOpaqueUserId(value);
  if (key === "template_id") return isOpaqueTemplateId(value);
  return uuidPattern.test(value);
}
const safeSegments = new Set(
  "api v1 jobs uploads upload request-token complete auth me login logout unauthorised analytics activity adoption audio-recordings simple-upload recording-details users templates folders announcements prompts chat analysis analysis-document transcription transcript speakers reprocess sharing health files status".split(
    " ",
  ),
);

export function safePath(path: string): string {
  return path
    .split("?", 1)[0]
    .split("/")
    .map((segment) =>
      safeSegments.has(segment) || !segment ? segment : "[id]",
    )
    .join("/");
}

export function sonicApiOrigins(): Array<string> {
  const candidates = [
    window.location.origin,
    import.meta.env.VITE_API_URL,
    import.meta.env.VITE_BACKEND_DIRECT_URL,
    ...(getRuntimeConfig()?.telemetry?.apiOrigins ?? []),
  ];
  return [
    ...new Set(
      candidates
        .filter(Boolean)
        .map((value) => new URL(value, window.location.origin).origin),
    ),
  ];
}

export function sanitizeTelemetry(item: ITelemetryItem): boolean {
  const data = item.baseData;
  if (!data) return true;
  if (item.baseType === "RemoteDependencyData") {
    const url = new URL(
      String(data.data || data.target || ""),
      window.location.origin,
    );
    data.data = `${url.origin}/[resource]`;
    // The channel parses target as an absolute URL while constructing its
    // envelope. Keeping the scheme preserves the real dependency host.
    data.target = url.origin;
    data.name = `${data.type || "HTTP"} ${sonicApiOrigins().includes(url.origin) ? safePath(url.pathname) : "/[resource]"}`;
  }
  if (
    item.baseType === "PageviewData" ||
    item.baseType === "PageviewPerformanceData"
  ) {
    data.uri = `${window.location.origin}${safePath(new URL(String(data.uri || window.location.href), window.location.origin).pathname)}`;
    data.name = safePath(new URL(data.uri).pathname);
    data.refUri = undefined;
    // The SDK can defer page views until navigation timings are available.
    // Keep the context from navigation time, then scrub the custom data below.
    const traceId = item.data?.navigation_trace_id;
    const spanId = item.data?.navigation_span_id;
    if (
      typeof traceId === "string" && /^[\da-f]{32}$/.test(traceId) &&
      typeof spanId === "string" && /^[\da-f]{16}$/.test(spanId)
    ) {
      item.ext = {
        ...item.ext,
        trace: {
          ...item.ext?.trace,
          traceID: traceId,
          parentID: spanId,
          name: data.name,
        },
      };
    }
  }
  if (item.baseType === "ExceptionData") {
    if (data.exceptions) {
      data.exceptions = data.exceptions.filter(
        (exception: { typeName?: string }) =>
          exception.typeName !== "AbortError" &&
          !isInteractionRequiredType(exception.typeName),
      );
      if (data.exceptions.length === 0) return false;
    }
    for (const exception of data.exceptions ?? []) {
      exception.message = exception.typeName || "ApplicationError";
      exception.stack = undefined;
      for (const frame of exception.parsedStack ?? []) {
        const column =
          /:(\d+):(\d+)\)?\s*$/.exec(String(frame.assembly ?? ""))?.[2] ?? "0";
        const source = new URL(
          String(frame.fileName ?? ""),
          window.location.origin,
        );
        const filename = source.pathname.split("/").at(-1) ?? "";
        const isCodeArtifact =
          /^[\w.-]+\.(?:[cm]?js|jsx|ts|tsx)$/.test(filename) &&
          /\/(?:assets|src|node_modules)\//.test(source.pathname);
        frame.fileName = `${source.origin}${isCodeArtifact ? source.pathname : safePath(source.pathname)}`;
        frame.method = "[function]";
        // Keep the numeric column needed to resolve minified source maps, while
        // replacing the original source line and any embedded message/query.
        frame.assembly = `at [function] (${frame.fileName}:${Number(frame.line) || 0}:${column})`;
      }
    }
  }
  if (item.baseType === "MessageData") return false;
  const attributes = { ...item.data, ...data.properties };
  const safe: Record<string, string | number> = {};
  const identifiers = new Set([
    "event_id",
    "action_id",
    "user_id",
    "job_id",
    "operation_id",
    "template_id",
    "request_id",
    "page_instance_id",
    "previous_page_instance_id",
  ]);
  const fixed = new Set([
    "schema_version",
    "feature",
    "stage",
    "timestamp",
    "source",
    "initiator",
    "milestone",
    "availability",
    "environment",
    "release",
    "error_type",
  ]);
  for (const [key, value] of Object.entries(attributes)) {
    const browserValue = safeBrowserDiagnostic(key, value);
    if (browserValue !== undefined) {
      safe[key] = browserValue;
    } else if (
      key === "page_path" &&
      typeof value === "string" &&
      value.startsWith("/")
    ) {
      safe[key] = safePath(value);
    } else if (key === "error_code") {
      const code = safeDiagnosticCode(value);
      if (code) safe[key] = code;
    } else if (key === "error_status") {
      const status = safeDiagnosticStatus(value);
      if (status) safe[key] = status;
    } else if (
      identifiers.has(key) &&
      typeof value === "string" &&
      isApprovedIdentifier(key, value)
    )
      safe[key] = value;
    else if (
      fixed.has(key) &&
      (typeof value === "string" || typeof value === "number")
    )
      safe[key] = value;
  }
  data.properties = safe;
  // Automatic exceptions also carry raw message/URL fields in item.data.
  // The channel merges these into properties after initializers have run.
  item.data = {};
  // Application Insights can add raw page URLs and browser user-agent data.
  item.ext = { ...item.ext, web: undefined };
  if (item.tags) {
    for (const key of Object.keys(item.tags)) {
      if (key.includes("user.authUserId") && !userId) delete item.tags[key];
      if (key === "ai.operation.name")
        item.tags[key] = safePath(String(item.tags[key]));
    }
  }
  return true;
}

export function initializeTelemetry(): void {
  if (started) return;
  started = true;
  const config = getRuntimeConfig()?.telemetry;
  adoptionEnabled =
    config?.adoptionEnabled ??
    import.meta.env.VITE_SONIC_ADOPTION_ENABLED === "true";
  diagnosticsEnabled =
    config?.diagnosticsEnabled ??
    import.meta.env.VITE_SONIC_DIAGNOSTICS_ENABLED === "true";
  const connectionString =
    config?.connectionString ??
    import.meta.env.VITE_APPLICATIONINSIGHTS_CONNECTION_STRING;
  if (!connectionString || (!adoptionEnabled && !diagnosticsEnabled)) return;
  const browserErrors = new WeakSet<Error>();
  const captureBrowserError = (
    error: unknown,
    context: ErrorLocation & { source: BrowserErrorSource },
  ) => {
    // Vite dispatches preloadError before rejecting with the same Error. Keep
    // its more specific source without counting the rejection a second time.
    if (error instanceof Error) {
      if (browserErrors.has(error)) return;
      browserErrors.add(error);
    }
    captureException(error, {}, context);
  };
  const unhandledError = (event: ErrorEvent) =>
    captureBrowserError(
      event.error ?? new Error(event.message || "JavaScriptError"),
      {
        source: "window_error",
        filename: event.filename,
        line: event.lineno,
        column: event.colno,
      },
    );
  const unhandledRejection = (event: PromiseRejectionEvent) =>
    captureBrowserError(event.reason, { source: "unhandled_rejection" });
  const preloadError = (event: Event) =>
    captureBrowserError((event as Event & { payload?: unknown }).payload, {
      source: "module_preload",
    });
  const pageHidden = () => recordBrowserLifecycle("page_hidden");
  const pageShown = () => recordBrowserLifecycle("page_shown");
  const workerChanged = () =>
    recordBrowserLifecycle("worker_controller_changed");
  if (diagnosticsEnabled) {
    window.addEventListener("error", unhandledError);
    window.addEventListener("unhandledrejection", unhandledRejection);
    window.addEventListener("vite:preloadError", preloadError);
    window.addEventListener("pagehide", pageHidden);
    window.addEventListener("pageshow", pageShown);
    browserServiceWorker()?.addEventListener("controllerchange", workerChanged);
    recordBrowserLifecycle("page_started");
  }
  // Loading the SDK never delays authentication or rendering.
  void import("@microsoft/applicationinsights-web")
    .then(({ ApplicationInsights }) => {
      sdk = new ApplicationInsights({
        config: {
          connectionString,
          samplingPercentage: 100,
          distributedTracingMode: 2,
          enableCorsCorrelation: true,
          correlationHeaderDomains: sonicApiOrigins().map(
            (origin) => new URL(origin).host,
          ),
          correlationHeaderExcludedDomains: [
            "*.blob.core.windows.net",
            "login.microsoftonline.com",
            "graph.microsoft.com",
          ],
          enableAutoRouteTracking: false,
          // Capture original Error objects through the handlers above. SDK
          // automatic wrappers stringify them and lose their exception type.
          disableExceptionTracking: true,
          enableUnhandledPromiseRejectionTracking: false,
          disableAjaxTracking: !diagnosticsEnabled,
          disableFetchTracking: !diagnosticsEnabled,
          enableRequestHeaderTracking: false,
          enableResponseHeaderTracking: false,
          enableAjaxErrorStatusText: false,
          enableSessionStorageBuffer: false,
          disableCookiesUsage: true,
          eventsLimitInMem: 256,
          maxBatchSizeInBytes: 64000,
          maxBatchInterval: 15000,
          maxAjaxCallsPerView: 2000,
          disableFlushOnBeforeUnload: false,
        },
      });
      sdk.addTelemetryInitializer((item) => {
        item.tags = item.tags ?? [];
        item.tags["ai.cloud.role"] = "sonic-browser";
        item.tags["ai.application.ver"] =
          config?.release ?? import.meta.env.VITE_SONIC_RELEASE ?? "local";
        item.baseData = item.baseData ?? {};
        item.baseData.properties = {
          ...item.baseData.properties,
          environment: config?.environment ?? import.meta.env.MODE,
        };
        return sanitizeTelemetry(item);
      });
      sdk.loadAppInsights();
      sdk.addDependencyInitializer((details) => !details.aborted);
      sdk.core.getNotifyMgr().addNotificationListener({
        eventsDiscarded: (events) => {
          dropped += events.length;
        },
      });
      if (userId) sdk.setAuthenticatedUserContext(userId);
      pending.splice(0).forEach(sendFeature);
      pendingExceptions
        .splice(0)
        .forEach((item) => sendException(item.error, item.properties));
      pendingLifecycle.splice(0).forEach(sendBrowserLifecycle);
      if (pendingNavigation) {
        trackNavigation(pendingNavigation);
        pendingNavigation = undefined;
      }
    })
    .catch(() => {
      window.removeEventListener("error", unhandledError);
      window.removeEventListener("unhandledrejection", unhandledRejection);
      window.removeEventListener("vite:preloadError", preloadError);
      window.removeEventListener("pagehide", pageHidden);
      window.removeEventListener("pageshow", pageShown);
      browserServiceWorker()?.removeEventListener(
        "controllerchange",
        workerChanged,
      );
      dropped += pending.length;
      dropped += pendingExceptions.length;
      pending.length = 0;
      pendingExceptions.length = 0;
      pendingLifecycle.length = 0;
    });
}

export function setTelemetryUser(id: unknown): void {
  const next = typeof id === "string" && isOpaqueUserId(id) ? id : undefined;
  if (next !== userId) exposures.clear();
  userId = next;
  try {
    if (userId) sdk?.setAuthenticatedUserContext(userId);
    else sdk?.clearAuthenticatedUserContext();
  } catch {
    dropped++;
  }
}

let pendingTemplateHashes = 0;
function sendFeature(event: PendingEvent): void {
  const template = event.dimensions.template_id;
  if (
    template &&
    !isOpaqueTemplateId(template) &&
    template.length <= 512 &&
    /^subcategory_[0-9]{13}_.+$/u.test(template)
  ) {
    if (pendingTemplateHashes >= 128) {
      dropped++;
      return;
    }
    pendingTemplateHashes++;
    // Web Crypto runs asynchronously; user interactions never await hashing.
    void Promise.resolve()
      .then(() =>
        crypto.subtle.digest("SHA-256", new TextEncoder().encode(template)),
      )
      .then((digest) => {
        const hash = Array.from(new Uint8Array(digest), (byte) =>
          byte.toString(16).padStart(2, "0"),
        ).join("");
        sendFeature({
          ...event,
          dimensions: {
            ...event.dimensions,
            template_id: `template_sha256_${hash}`,
          },
        });
      })
      .catch(() => {
        dropped++;
      })
      .finally(() => {
        pendingTemplateHashes--;
      });
    return;
  }
  const { dimensions, ...contract } = event;
  try {
    sdk?.trackEvent(
      { name: "sonic.feature_usage.v1" },
      { schema_version: "1", ...contract, ...dimensions },
    );
  } catch {
    dropped++;
  }
}

export function newActionId(): string {
  return crypto.randomUUID();
}

export function featureEvent(
  feature: Feature,
  stage: Stage,
  dimensions: FeatureDimensions = {},
  actionId = newActionId(),
): string {
  if (!adoptionEnabled || !userId) return actionId;
  const event = {
    feature,
    stage,
    dimensions,
    action_id: actionId,
    event_id: newActionId(),
    timestamp: new Date().toISOString(),
    user_id: userId,
  };
  if (sdk) sendFeature(event);
  else if (pending.length < 128) pending.push(event);
  else dropped++;
  return actionId;
}

export function exposeFeature(
  feature: Feature,
  dimensions: FeatureDimensions = {},
): void {
  if (!userId) return;
  const scope = dimensions.template_id ?? dimensions.job_id ?? "";
  const key = `${userId}:${feature}:${scope}:${dimensions.availability ?? "available"}:${new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/London" }).format(new Date())}`;
  if (exposures.has(key)) return;
  if (exposures.size >= 512) exposures.delete(exposures.values().next().value!);
  exposures.add(key);
  featureEvent(feature, "exposed", dimensions);
}

function generateW3cHexId(bytes: number): string {
  const buffer = new Uint8Array(bytes);
  crypto.getRandomValues(buffer);
  // W3C TraceContext forbids all-zero trace or span IDs.
  if (buffer.every((value) => value === 0)) buffer[bytes - 1] = 1;
  return Array.from(buffer, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

export function trackNavigation(pathname: string): void {
  if (!diagnosticsEnabled) return;
  const safePathname = safePath(pathname);
  if (!sdk) {
    pendingNavigation = safePathname;
    return;
  }
  try {
    const traceCtx = sdk.getTraceCtx();
    if (traceCtx && safePathname !== lastNavigatedPath) {
      traceCtx.traceId = generateW3cHexId(16);
      traceCtx.spanId = generateW3cHexId(8);
      traceCtx.pageName = safePathname;
      lastNavigatedPath = safePathname;
    }
    sdk.trackPageView({
      name: safePathname,
      uri: `${window.location.origin}${safePathname}`,
      properties: traceCtx ? {
        navigation_trace_id: traceCtx.traceId,
        navigation_span_id: traceCtx.spanId,
      } : undefined,
    });
    if (dropped)
      sdk.trackMetric({ name: "sonic.telemetry.dropped", average: dropped });
  } catch {
    dropped++;
  }
}

export function captureException(
  error: unknown,
  identifiers: { job_id?: string; action_id?: string } = {},
  context: ErrorLocation & { source?: BrowserErrorSource } = {},
): void {
  if (!diagnosticsEnabled) return;
  if (
    error instanceof Error &&
    ["AbortError", "CanceledError"].includes(error.name)
  )
    return;
  if (isExpectedAuthError(error) || isExpectedOfflineError(error)) return;
  const original =
    error instanceof Error ? error : new Error("HandledApplicationError");
  const sanitized = new Error(original.name);
  sanitized.name = original.name;
  const stack = browserExceptionStack(original, context);
  sanitized.stack = stack.stack;
  sendException(sanitized, {
    ...identifiers,
    error_type: original.name,
    ...failureDiagnostics(error),
    ...browserContext(),
    page_path: safePath(window.location.pathname),
    error_reason: browserFailureReason(error),
    error_source: context.source ?? "handled",
    error_stack: stack.error_stack,
  });
}

function sendException(error: Error, properties: ExceptionProperties): void {
  if (!sdk) {
    if (pendingExceptions.length < 32)
      pendingExceptions.push({ error, properties });
    else dropped++;
    return;
  }
  try {
    sdk.trackException({
      exception: error,
      properties,
    });
  } catch {
    dropped++;
  }
}

export function recordBrowserLifecycle(event: BrowserLifecycleEvent): void {
  if (!diagnosticsEnabled) return;
  const properties = {
    ...noteBrowserLifecycle(event),
    page_path: safePath(window.location.pathname),
  };
  if (!sdk) {
    if (pendingLifecycle.length < 16) pendingLifecycle.push(properties);
    else dropped++;
    return;
  }
  sendBrowserLifecycle(properties);
}

function sendBrowserLifecycle(
  properties: Record<string, string | number | undefined>,
): void {
  try {
    sdk?.trackEvent({ name: "sonic.browser_lifecycle.v1", properties });
    // Send the reload reason before the old document is discarded. This does
    // not wait for the exporter or delay navigation if telemetry is unavailable.
    if (
      [
        "worker_reload_requested",
        "manual_reload_requested",
        "page_hidden",
      ].includes(String(properties.lifecycle_event))
    )
      void Promise.resolve(sdk?.flush(true)).catch(() => {
        dropped++;
      });
  } catch {
    dropped++;
  }
}
