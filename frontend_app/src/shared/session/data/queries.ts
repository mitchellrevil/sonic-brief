import { queryOptions } from "@tanstack/react-query";

import { getCurrentAuthUser } from "./api";
import type { AuthSessionState, AuthSessionUser } from "./types";
import { getOfflineUser, rememberOfflineUser } from "@/lib/offline-template-store";
import { PermissionLevel } from "@/types/permissions";
import { ApiError } from "@/lib/errors/ApiError";
import { NetworkError } from "@/lib/errors/NetworkError";
import { setTelemetryUser } from "@/lib/telemetry";


interface BackendUser {
  user_id: string;
  email: string;
  permission?: PermissionLevel;
  permission_level?: PermissionLevel;
  transcription_method?: "AZURE_AI_SPEECH" | "GPT4O_AUDIO";
  favourite_prompt_ids?: Array<string>;
  business_unit_id?: string | null;
  business_unit_ids?: Array<string>;
  business_unit_names?: Array<string>;
  auth_source?: "entra" | "password";
  editor_usage_agreement_accepted?: boolean;
  editor_usage_agreement_accepted_at?: string | null;
}

export const authSessionQueryKey = ["auth", "session"] as const;

export function shouldRetryAuthSession(failureCount: number, error: unknown): boolean {
  if (failureCount >= 2) return false;
  if (error instanceof NetworkError) return !error.isOffline;
  return error instanceof ApiError && [429, 502, 503, 504].includes(error.status);
}

export function normalizeAuthSessionUser(user: BackendUser): AuthSessionUser {
  return {
    ...user,
    permission:
      user.permission || user.permission_level || PermissionLevel.USER,
    editor_usage_agreement_accepted:
      user.editor_usage_agreement_accepted === true,
  };
}

export function getAuthSessionQuery() {
  return queryOptions<AuthSessionState>({
    queryKey: authSessionQueryKey,
    networkMode: "always",
    queryFn: async ({ signal }) => {
      if (!navigator.onLine) {
        const user = getOfflineUser();
        if (user) { setTelemetryUser(user.user_id); return user; }
        throw new Error("Connect to the internet and sign in before using Sonic Brief offline.");
      }
      const result = await getCurrentAuthUser();
      const backendUser = unwrapAuthUser(result);
      signal.throwIfAborted();
      const user = normalizeAuthSessionUser(backendUser);
      rememberOfflineUser(user);
      return user;
    },
    staleTime: 60 * 1000,
    gcTime: 5 * 60 * 1000,
    retry: shouldRetryAuthSession,
    retryDelay: (attemptIndex) => 1000 * 2 ** attemptIndex,
    refetchOnMount: true,
    refetchOnWindowFocus: false,
    meta: {
      suppressGlobalErrorToast: true,
    },
  });
}

function unwrapAuthUser(result: unknown): BackendUser {
  const user =
    result &&
    typeof result === "object" &&
    "data" in result &&
    result.data
      ? result.data
      : result;

  if (
    !user ||
    typeof user !== "object" ||
    !("user_id" in user) ||
    typeof user.user_id !== "string" ||
    !("email" in user) ||
    typeof user.email !== "string"
  ) {
    throw new Error("The app returned an invalid signed-in user profile.");
  }

  return user as BackendUser;
}
