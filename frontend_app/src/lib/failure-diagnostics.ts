import { authDiagnosticCode, safeAuthDiagnosticCode } from "./auth-diagnostics";

// Fixed SDK and Storage service codes only. Error messages, request/response
// objects and arbitrary service codes must never become telemetry properties.
const storageDiagnosticCodes = new Set([
  "REQUEST_SEND_ERROR",
  "PARSE_ERROR",
  "AuthenticationFailed",
  "AuthorizationFailure",
  "AuthorizationPermissionMismatch",
  "BlobNotFound",
  "ContainerNotFound",
  "ConditionNotMet",
  "ServerBusy",
  "OperationTimedOut",
  "InvalidBlockList",
  "InvalidBlock",
  "RequestBodyTooLarge",
]);

export function safeDiagnosticCode(value: unknown): string | undefined {
  if (typeof value === "string" && storageDiagnosticCodes.has(value))
    return value;
  return safeAuthDiagnosticCode(value);
}

export function safeDiagnosticStatus(value: unknown): number | undefined {
  return typeof value === "number" &&
    Number.isInteger(value) &&
    value >= 100 &&
    value <= 599
    ? value
    : undefined;
}

export function failureDiagnostics(error: unknown): {
  error_code?: string;
  error_status?: number;
} {
  const seen = new Set<Error>();
  let current = error;
  for (let depth = 0; depth < 4 && current instanceof Error; depth++) {
    if (seen.has(current)) break;
    seen.add(current);
    if (current.name === "RestError") {
      return {
        error_code:
          "code" in current &&
          typeof current.code === "string" &&
          storageDiagnosticCodes.has(current.code)
            ? current.code
            : undefined,
        error_status:
          "statusCode" in current
            ? safeDiagnosticStatus(current.statusCode)
            : undefined,
      };
    }
    current = current.cause;
  }
  return { error_code: authDiagnosticCode(error) };
}
