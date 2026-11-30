import { clearOfflineUser } from "@/lib/offline-template-store";
import { setTelemetryUser } from "@/lib/telemetry";

const AUTH_LOCAL_STORAGE_KEYS = [
  "ms_profile_image",
  "permission",
  "profile",
  "user",
] as const;

export const PASSWORD_AUTH_TOKEN_KEY = "sonic_brief_password_auth_token";

const AUTH_SESSION_STORAGE_KEYS = [
  PASSWORD_AUTH_TOKEN_KEY,
] as const;

export function clearClientSessionState(): void {
  setTelemetryUser(undefined);
  if (typeof window === "undefined") {
    return;
  }

  window.dispatchEvent(new Event("sonic:auth-session-cleared"));
  clearOfflineUser();

  for (const key of AUTH_LOCAL_STORAGE_KEYS) {
    window.localStorage.removeItem(key);
  }

  for (const key of AUTH_SESSION_STORAGE_KEYS) {
    window.sessionStorage.removeItem(key);
  }
}
