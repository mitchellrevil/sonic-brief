import { describe, expect, it } from "vitest";

import {
  normalizeAuthSessionUser,
  shouldRetryAuthSession,
} from "@/shared/session/data/queries";
import { ApiError } from "@/lib/errors/ApiError";
import { NetworkError } from "@/lib/errors/NetworkError";
import { PermissionLevel } from "@/types/permissions";

describe("auth session retries", () => {
  it("retries transient network failures twice", () => {
    const error = new NetworkError("Network request failed");
    expect(shouldRetryAuthSession(1, error)).toBe(true);
    expect(shouldRetryAuthSession(2, error)).toBe(false);
  });

  describe("auth session user normalization", () => {
    it("treats accounts without an agreement flag as not yet accepted", () => {
      expect(
        normalizeAuthSessionUser({
          user_id: "editor-1",
          email: "editor@example.com",
          permission: PermissionLevel.EDITOR,
        }).editor_usage_agreement_accepted,
      ).toBe(false);
    });

    it("preserves a persisted agreement acceptance", () => {
      expect(
        normalizeAuthSessionUser({
          user_id: "editor-1",
          email: "editor@example.com",
          permission: PermissionLevel.EDITOR,
          editor_usage_agreement_accepted: true,
        }).editor_usage_agreement_accepted,
      ).toBe(true);
    });
  });

  it("does not retry offline or rejected sessions", () => {
    expect(shouldRetryAuthSession(1, new NetworkError("Offline", { isOffline: true }))).toBe(false);
    expect(shouldRetryAuthSession(1, new ApiError("Unauthorized", { status: 401 }))).toBe(false);
    expect(shouldRetryAuthSession(1, new ApiError("Forbidden", { status: 403 }))).toBe(false);
  });

  it("retries temporary server failures but not permanent responses", () => {
    expect(shouldRetryAuthSession(1, new ApiError("Unavailable", { status: 503 }))).toBe(true);
    expect(shouldRetryAuthSession(1, new ApiError("Bad request", { status: 400 }))).toBe(false);
  });
});
