import { QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import * as sessionApi from "@/shared/session/data/api";
import { createQueryClient } from "@/tests/test-utils";
import { useAuthActions } from "@/shared/session/hooks/useAuthActions";

const mocks = vi.hoisted(() => {
  const loginPopup = vi.fn();
  const setActiveAccount = vi.fn();
  return {
    loginPopup,
    instance: { loginPopup, setActiveAccount },
  };
});

vi.mock("@azure/msal-react", () => ({
  useMsal: () => ({ instance: mocks.instance, inProgress: "none" }),
}));

vi.mock("@/shared/session/config/msal", () => ({
  entraApiTokenRequest: { scopes: ["api://test/access"] },
  isMicrosoftAuthConfigured: true,
  microsoftLoginRequest: {},
  shouldUseMicrosoftRedirect: () => false,
}));

vi.mock("@/shared/session/lib/msal", () => ({
  msalInstance: {},
}));

describe("useAuthActions", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("surfaces profile-loading errors after Microsoft sign-in succeeds", async () => {
    const account = { username: "editor@example.com" };
    const profileError = new Error("The profile service rejected the request.");
    mocks.loginPopup.mockResolvedValue({ account });
    vi.spyOn(sessionApi, "getCurrentAuthUser").mockRejectedValue(profileError);

    const queryClient = createQueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useAuthActions(), { wrapper });

    await expect(result.current.signInWithMicrosoft()).rejects.toBe(profileError);
    expect(mocks.instance.setActiveAccount).toHaveBeenCalledWith(account);
  });
});
