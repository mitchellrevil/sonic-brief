import { useMsal } from "@azure/msal-react";
import { useQueryClient } from "@tanstack/react-query";

import { loginWithCredentials, logoutSession } from "../data/api";
import { authSessionQueryKey, getAuthSessionQuery } from "../data/queries";
import {
  isMicrosoftAuthConfigured,
  microsoftLoginRequest,
  shouldUseMicrosoftRedirect,
} from "../config/msal";
import { clearClientSessionState } from "../lib/auth-storage";
import type { AuthSessionUser } from "../data/types";

interface MicrosoftSignInOptions {
  overrideInteractionInProgress?: boolean;
}

export function useAuthActions() {
  const queryClient = useQueryClient();
  const { instance, inProgress } = useMsal();

  const refreshAuthSession = async (): Promise<AuthSessionUser> => {
    queryClient.removeQueries({ queryKey: authSessionQueryKey });

    const user = await queryClient.fetchQuery(getAuthSessionQuery());
    if (!user) {
      throw new Error("The app returned an empty signed-in user profile.");
    }
    return user;
  };

  const signInWithCredentials = async (
    email: string,
    password: string,
  ): Promise<AuthSessionUser> => {
    await loginWithCredentials(email, password);
    return refreshAuthSession();
  };

  const signInWithMicrosoft = async (
    options?: MicrosoftSignInOptions,
  ): Promise<AuthSessionUser> => {
    if (!isMicrosoftAuthConfigured) {
      throw new Error("Microsoft sign-in is not configured for this environment.");
    }

    if (shouldUseMicrosoftRedirect()) {
      await instance.loginRedirect({
        ...microsoftLoginRequest,
        redirectStartPage: window.location.href,
      });
      throw new Error("Microsoft sign-in did not redirect to the identity provider.");
    }

    const response = await instance.loginPopup({
      ...microsoftLoginRequest,
      overrideInteractionInProgress: options?.overrideInteractionInProgress,
    });

    instance.setActiveAccount(response.account);

    return refreshAuthSession();
  };

  const signOut = async (): Promise<void> => {
    const account = instance.getActiveAccount() ?? instance.getAllAccounts().at(0) ?? null;

    try {
      await logoutSession();
    } catch {
      // Local sign-out should still complete when the server session is already invalid.
    }

    await queryClient.cancelQueries();

    queryClient.setQueryData(authSessionQueryKey, null);
    queryClient.removeQueries({
      predicate: (query) => query.queryKey[0] !== "auth",
    });

    if (account) {
      await instance.clearCache({ account });
    } else {
      await instance.clearCache();
    }

    instance.setActiveAccount(null);
    await clearClientSessionState();
  };

  return {
    signInWithCredentials,
    signInWithMicrosoft,
    signOut,
    refreshAuthSession,
    msalInProgress: inProgress,
    isMicrosoftConfigured: isMicrosoftAuthConfigured,
  };
}
