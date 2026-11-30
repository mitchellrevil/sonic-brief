import { describe, expect, it } from "vitest";
import { queryClient } from "@/app/providers/query-client";
import { ApiError } from "@/lib/errors/ApiError";
import { NetworkError } from "@/lib/errors/NetworkError";
import { AuthInteractionRequiredError } from "@/shared/session/lib/auth-token";

describe("queryClient retry policy", () => {
  const retry = queryClient.getDefaultOptions().queries?.retry as (
    failureCount: number,
    error: unknown,
  ) => boolean;

  it("does not retry 4xx ApiError, offline NetworkError, or AuthInteractionRequiredError", () => {
    expect(retry(0, new ApiError("Not found", { status: 404 }))).toBe(false);
    expect(retry(0, new ApiError("Unauthorized", { status: 401 }))).toBe(false);
    expect(retry(0, new NetworkError("Offline", { isOffline: true }))).toBe(false);
    expect(retry(0, new AuthInteractionRequiredError())).toBe(false);
  });

  it("retries transient 5xx ApiError and online NetworkError up to 2 times", () => {
    expect(retry(0, new ApiError("Server error", { status: 500 }))).toBe(true);
    expect(retry(1, new ApiError("Server error", { status: 500 }))).toBe(true);
    expect(retry(2, new ApiError("Server error", { status: 500 }))).toBe(false);
    expect(retry(0, new NetworkError("Transient", { isOffline: false }))).toBe(true);
  });
});
