import { getRememberedUser } from "./offline-template-store";

export function recordingDatabaseName(prefix: string): string {
  const userId = getRememberedUser()?.user_id;
  if (!userId) {
    throw new Error("Sign in before accessing saved recordings.");
  }

  return `${prefix}:${encodeURIComponent(userId)}`;
}
