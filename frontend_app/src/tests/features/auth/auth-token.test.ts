import { AuthError, BrowserAuthErrorCodes, InteractionRequiredAuthError } from "@azure/msal-browser";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthInteractionRequiredError, getAccessToken } from "@/shared/session/lib/auth-token";

const mocks = vi.hoisted(() => ({
  acquireTokenSilent: vi.fn(),
  notifyAuthSessionInvalidated: vi.fn(),
  account: { homeAccountId: "account-1" },
}));

vi.mock("@/shared/session/config/msal", () => ({
  isMicrosoftAuthConfigured: true,
  entraApiTokenRequest: { scopes: ["api://sonic/access"] },
}));
vi.mock("@/shared/session/lib/msal", () => ({
  msalInstance: {
    getActiveAccount: () => mocks.account,
    acquireTokenSilent: mocks.acquireTokenSilent,
  },
}));
vi.mock("@/shared/session/lib/auth-events", () => ({
  notifyAuthSessionInvalidated: mocks.notifyAuthSessionInvalidated,
}));

describe("API token renewal", () => {
  beforeEach(() => {
    mocks.acquireTokenSilent.mockReset();
    mocks.notifyAuthSessionInvalidated.mockClear();
    sessionStorage.clear();
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
  });

  it("returns a silently renewed token for the current account", async () => {
    mocks.acquireTokenSilent.mockResolvedValue({ accessToken: "renewed-token" });
    await expect(getAccessToken({ forceRefresh: true })).resolves.toBe("renewed-token");
    expect(mocks.acquireTokenSilent).toHaveBeenCalledWith({
      scopes: ["api://sonic/access"], account: mocks.account, forceRefresh: true,
    });
    expect(mocks.notifyAuthSessionInvalidated).not.toHaveBeenCalled();
  });

  it.each([
    BrowserAuthErrorCodes.postRequestFailed,
    BrowserAuthErrorCodes.getRequestFailed,
    BrowserAuthErrorCodes.noNetworkConnectivity,
  ])("reports MSAL %s as connectivity failure with its diagnostic cause", async (code) => {
    const msalError = new AuthError(code, "test-correlation-id");
    mocks.acquireTokenSilent.mockRejectedValue(msalError);
    await expect(getAccessToken({ forceRefresh: true })).rejects.toMatchObject({
      name: "NetworkError", isOffline: false, cause: msalError,
    });
    expect(mocks.notifyAuthSessionInvalidated).not.toHaveBeenCalled();
  });

  it("marks offline renewal failure without invalidating the remembered session", async () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    mocks.acquireTokenSilent.mockRejectedValue(new AuthError(BrowserAuthErrorCodes.noNetworkConnectivity, ""));
    await expect(getAccessToken()).rejects.toMatchObject({ name: "NetworkError", isOffline: true });
    expect(mocks.notifyAuthSessionInvalidated).not.toHaveBeenCalled();
  });

  it("classifies interactive sign-in without owning session invalidation", async () => {
    mocks.acquireTokenSilent.mockRejectedValue(new InteractionRequiredAuthError("interaction_required", ""));
    await expect(getAccessToken()).rejects.toBeInstanceOf(AuthInteractionRequiredError);
    expect(mocks.notifyAuthSessionInvalidated).not.toHaveBeenCalled();
  });

  it("preserves unexpected renewal errors for diagnosis without invalidating the session", async () => {
    const error = new Error("Unexpected configuration failure");
    mocks.acquireTokenSilent.mockRejectedValue(error);
    await expect(getAccessToken()).rejects.toBe(error);
    expect(mocks.notifyAuthSessionInvalidated).not.toHaveBeenCalled();
  });

  it("coalesces concurrent silent renewals into a single MSAL call", async () => {
    let resolveToken!: (value: { accessToken: string }) => void;
    mocks.acquireTokenSilent.mockImplementationOnce(
      () => new Promise((resolve) => { resolveToken = resolve; }),
    );

    const first = getAccessToken();
    const second = getAccessToken();
    const third = getAccessToken();

    expect(mocks.acquireTokenSilent).toHaveBeenCalledOnce();
    resolveToken({ accessToken: "shared-token" });

    await expect(Promise.all([first, second, third])).resolves.toEqual([
      "shared-token",
      "shared-token",
      "shared-token",
    ]);

    mocks.acquireTokenSilent.mockResolvedValueOnce({ accessToken: "next-token" });
    await expect(getAccessToken()).resolves.toBe("next-token");
    expect(mocks.acquireTokenSilent).toHaveBeenCalledTimes(2);
  });

  it("shares an in-flight forced renewal with concurrent standard callers", async () => {
    let resolveToken!: (value: { accessToken: string }) => void;
    mocks.acquireTokenSilent.mockImplementationOnce(
      () => new Promise((resolve) => { resolveToken = resolve; }),
    );

    const forced = getAccessToken({ forceRefresh: true });
    const standard = getAccessToken();

    expect(mocks.acquireTokenSilent).toHaveBeenCalledOnce();
    resolveToken({ accessToken: "fresh-token" });

    await expect(Promise.all([forced, standard])).resolves.toEqual([
      "fresh-token",
      "fresh-token",
    ]);
  });

  it("wraps offline MSAL timed_out as an offline NetworkError", async () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    const msalTimeout = new AuthError(BrowserAuthErrorCodes.timedOut, "timed out");
    mocks.acquireTokenSilent.mockRejectedValueOnce(msalTimeout);

    await expect(getAccessToken()).rejects.toMatchObject({
      name: "NetworkError",
      isOffline: true,
      cause: msalTimeout,
    });
  });
});
