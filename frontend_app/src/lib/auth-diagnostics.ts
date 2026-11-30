// Only fixed library codes may cross the telemetry boundary. MSAL messages,
// correlation IDs, claims and arbitrary provider codes can contain private data.
const authDiagnosticCodes = new Set([
  "no_network_connectivity",
  "network_error",
  "post_request_failed",
  "get_request_failed",
  "timed_out",
  "monitor_window_timeout",
  "native_handshake_timeout",
  "database_not_open",
  "database_unavailable",
  "invalid_cache_record",
  "cache_quota_exceeded",
  "cache_error_unknown",
  "no_token_request_cache_error",
  "unable_to_load_token",
  "crypto_key_not_found",
  "failed_to_parse_response",
]);

export function safeAuthDiagnosticCode(value: unknown): string | undefined {
  return typeof value === "string" && authDiagnosticCodes.has(value)
    ? value
    : undefined;
}

export function isInteractionRequiredType(name: unknown): boolean {
  return (
    name === "AuthInteractionRequiredError" ||
    name === "InteractionRequiredAuthError"
  );
}

export function isExpectedAuthError(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  if (isInteractionRequiredType(error.name)) return true;
  if (error.name !== "ApiError" || !("status" in error) || error.status !== 401)
    return false;
  if (
    !("metadata" in error) ||
    typeof error.metadata !== "object" ||
    error.metadata === null
  )
    return false;
  return (
    "authSessionInvalidated" in error.metadata &&
    error.metadata.authSessionInvalidated === true
  );
}

const offlineAuthDiagnosticCodes = new Set([
  "no_network_connectivity",
  "network_error",
  "post_request_failed",
  "get_request_failed",
  "timed_out",
]);

export function isExpectedOfflineError(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  if (
    error.name === "NetworkError" &&
    "isOffline" in error &&
    error.isOffline === true
  ) {
    return true;
  }
  const isOffline = typeof navigator !== "undefined" && !navigator.onLine;
  if (!isOffline) return false;
  if (error.name === "NetworkError") return true;
  const code = authDiagnosticCode(error);
  return code !== undefined && offlineAuthDiagnosticCodes.has(code);
}

export function authDiagnosticCode(error: unknown): string | undefined {
  const seen = new Set<Error>();
  let current = error;
  // API and network wrappers retain the original MSAL error as their cause.
  // Limit traversal so unexpected or cyclic cause chains cannot block capture.
  for (let depth = 0; depth < 4 && current instanceof Error; depth++) {
    if (seen.has(current)) return undefined;
    seen.add(current);
    if (
      [
        "AuthError",
        "BrowserAuthError",
        "ClientAuthError",
        "ServerError",
        "NetworkError",
      ].includes(current.name) &&
      "errorCode" in current
    ) {
      const code = safeAuthDiagnosticCode(current.errorCode);
      if (code) return code;
    }
    current = current.cause;
  }
  return undefined;
}
