// Raw exception messages can contain recording content or credentials. Export
// fixed categories instead, retaining code locations separately for source maps.
const reasons = [
  "module_load_failed",
  "network_request_failed",
  "null_property",
  "undefined_property",
  "not_callable",
  "not_iterable",
  "other",
] as const;
const sources = [
  "handled",
  "window_error",
  "unhandled_rejection",
  "module_preload",
  "bootstrap",
  "route",
] as const;
const lifecycleEvents = [
  "page_started",
  "page_hidden",
  "page_shown",
  "worker_controller_changed",
  "worker_update_available",
  "worker_reload_requested",
  "manual_reload_requested",
] as const;
export type BrowserErrorSource = (typeof sources)[number];
export type BrowserLifecycleEvent = (typeof lifecycleEvents)[number];
export type ErrorLocation = {
  filename?: string;
  line?: number;
  column?: number;
};

export function browserFailureReason(error: unknown): (typeof reasons)[number] {
  if (!(error instanceof Error)) return "other";
  const message = error.message;
  if (
    /failed to fetch dynamically imported module|error loading dynamically imported module|importing a module script failed|loading chunk .* failed|failed to load module script/i.test(
      message,
    )
  )
    return "module_load_failed";
  if (
    /failed to fetch|load failed|networkerror when attempting to fetch resource|network request failed/i.test(
      message,
    )
  )
    return "network_request_failed";
  if (
    /cannot read (?:properties|property) of null|null is not an object/i.test(
      message,
    )
  )
    return "null_property";
  if (
    /cannot read (?:properties|property) of undefined|undefined is not an object/i.test(
      message,
    )
  )
    return "undefined_property";
  if (/is not a function/i.test(message)) return "not_callable";
  if (/is not iterable/i.test(message)) return "not_iterable";
  return "other";
}

function codeLocation(
  location: string,
  line: number,
  column: number,
): string | undefined {
  try {
    const url = new URL(location, window.location.origin);
    // Only our emitted code is useful for our source maps. Extension URLs,
    // arbitrary filenames, query strings and function names never leave here.
    if (
      url.origin !== window.location.origin ||
      !/^\/(?:assets|src|node_modules)\/[\w./@-]+\.(?:[cm]?js|jsx|ts|tsx)$/.test(
        url.pathname,
      )
    )
      return;
    if (
      !Number.isSafeInteger(line) ||
      line < 1 ||
      !Number.isSafeInteger(column) ||
      column < 0
    )
      return;
    return `at [function] (${url.origin}${url.pathname}:${line}:${column})`;
  } catch {
    return;
  }
}

export function browserExceptionStack(
  error: Error,
  location: ErrorLocation = {},
) {
  const frames: Array<string> = [];
  for (const line of (error.stack ?? "").split("\n").slice(0, 64)) {
    // V8: at fn (https://...:line:column); Firefox/Safari: fn@https://...:line:column.
    const match = /(https?:\/\/[^\s)]+):(\d+):(\d+)\)?\s*$/.exec(line);
    if (!match) continue;
    const frame = codeLocation(match[1], Number(match[2]), Number(match[3]));
    if (frame) frames.push(frame);
    if (frames.length === 32) break;
  }
  if (frames.length)
    return {
      stack: `${error.name}\n${frames.join("\n")}`,
      error_stack: "original",
    };
  const fallback =
    location.filename &&
    codeLocation(location.filename, location.line ?? 0, location.column ?? 0);
  return fallback
    ? { stack: `${error.name}\n${fallback}`, error_stack: "event_location" }
    : { stack: undefined, error_stack: "unavailable" };
}

// Every added property is validated again at the export boundary, including
// queued telemetry. Never accept arbitrary diagnostic strings from callers.
const enums: Record<string, ReadonlyArray<string>> = {
  error_reason: reasons,
  error_source: sources,
  error_stack: ["original", "event_location", "unavailable"],
  navigation_type: [
    "navigate",
    "reload",
    "back_forward",
    "prerender",
    "unknown",
  ],
  visibility_state: ["visible", "hidden", "prerender", "unknown"],
  online_state: ["online", "offline"],
  worker_controlled: ["yes", "no"],
  lifecycle_event: lifecycleEvents,
  last_lifecycle_event: lifecycleEvents,
};
export function safeBrowserDiagnostic(
  key: string,
  value: unknown,
): string | number | undefined {
  if (
    typeof value === "string" &&
    Object.hasOwn(enums, key) &&
    enums[key].includes(value)
  )
    return value;
  if (
    ["page_age_ms", "last_lifecycle_age_ms"].includes(key) &&
    typeof value === "number" &&
    Number.isSafeInteger(value) &&
    value >= 0 &&
    value <= 30 * 86400000
  )
    return value;
  if (
    key === "script_release" &&
    typeof value === "string" &&
    /^(?:[a-f\d]{7,40}|local|unknown)$/.test(value)
  )
    return value;
  return undefined;
}

const startedAt = Date.now();
let pageInstanceId: string | undefined;
let previousPageInstanceId: string | undefined;
let lastLifecycle: { event: BrowserLifecycleEvent; time: number } | undefined;

export function browserServiceWorker(): ServiceWorkerContainer | undefined {
  return "serviceWorker" in navigator ? navigator.serviceWorker : undefined;
}

export function browserContext() {
  if (!pageInstanceId) {
    try {
      pageInstanceId = crypto.randomUUID();
      const previous = sessionStorage.getItem("sonic-diagnostic-page");
      if (
        previous &&
        /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i.test(
          previous,
        )
      )
        previousPageInstanceId = previous;
      sessionStorage.setItem("sonic-diagnostic-page", pageInstanceId);
    } catch {
      /* Diagnostics must not block the app if crypto or storage is unavailable. */
    }
  }
  const navigation =
    typeof performance.getEntriesByType === "function"
      ? performance.getEntriesByType("navigation")[0]
      : undefined;
  return {
    page_instance_id: pageInstanceId,
    previous_page_instance_id: previousPageInstanceId,
    script_release: import.meta.env.VITE_SONIC_RELEASE ?? "unknown",
    navigation_type: navigation?.type ?? "unknown",
    visibility_state: document.visibilityState,
    online_state: navigator.onLine ? "online" : "offline",
    worker_controlled: browserServiceWorker()?.controller ? "yes" : "no",
    page_age_ms: Math.max(0, Date.now() - startedAt),
    ...(lastLifecycle
      ? {
          last_lifecycle_event: lastLifecycle.event,
          last_lifecycle_age_ms: Math.max(0, Date.now() - lastLifecycle.time),
        }
      : {}),
  };
}

export function noteBrowserLifecycle(event: BrowserLifecycleEvent) {
  lastLifecycle = { event, time: Date.now() };
  return { ...browserContext(), lifecycle_event: event };
}
