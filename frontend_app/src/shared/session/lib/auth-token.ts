import {
  AuthError,
  BrowserAuthErrorCodes,
  InteractionRequiredAuthError,
} from "@azure/msal-browser";

import { entraApiTokenRequest, isMicrosoftAuthConfigured } from "../config/msal";
import { PASSWORD_AUTH_TOKEN_KEY } from "./auth-storage";
import { msalInstance } from "./msal";
import type { AccountInfo, SilentRequest } from "@azure/msal-browser";
import { NetworkError } from "@/lib/errors/NetworkError";

export class AuthInteractionRequiredError extends Error {
  constructor(message = "Interactive sign-in is required.") {
    super(message);
    this.name = "AuthInteractionRequiredError";
  }
}

export function getPasswordAuthToken(): string | null {
  if (typeof window === "undefined") {
    return null;
  }

  return window.sessionStorage.getItem(PASSWORD_AUTH_TOKEN_KEY);
}

export function setPasswordAuthToken(token: string | null): void {
  if (typeof window === "undefined") {
    return;
  }

  if (token) {
    window.sessionStorage.setItem(PASSWORD_AUTH_TOKEN_KEY, token);
  } else {
    window.sessionStorage.removeItem(PASSWORD_AUTH_TOKEN_KEY);
  }
}

export function getActiveAccount(): AccountInfo | null {
  const activeAccount = msalInstance.getActiveAccount();
  if (activeAccount) {
    return activeAccount;
  }

  const firstAccount = msalInstance.getAllAccounts().at(0) ?? null;
  if (firstAccount) {
    msalInstance.setActiveAccount(firstAccount);
  }

  return firstAccount;
}

const inFlightTokenRequests = new Map<string, Promise<string | null>>();

function tokenRequestKey(account: AccountInfo, forceRefresh: boolean): string {
  const accountKey =
    account.homeAccountId || account.localAccountId || account.username || "default";
  return `${accountKey}:${forceRefresh ? "force" : "cached"}`;
}

export async function getAccessToken(options?: {
  forceRefresh?: boolean;
  allowPasswordToken?: boolean;
}): Promise<string | null> {
  const passwordToken = getPasswordAuthToken();
  if (passwordToken && options?.allowPasswordToken !== false) {
    return passwordToken;
  }

  if (!isMicrosoftAuthConfigured) {
    return null;
  }

  const account = getActiveAccount();
  if (!account || entraApiTokenRequest.scopes.length === 0) {
    return null;
  }

  const forceRefresh = options?.forceRefresh === true;
  const key = tokenRequestKey(account, forceRefresh);
  const forceKey = tokenRequestKey(account, true);
  const existing =
    inFlightTokenRequests.get(key) ??
    (!forceRefresh ? inFlightTokenRequests.get(forceKey) : undefined);
  if (existing) {
    return existing;
  }

  const request: SilentRequest = {
    ...entraApiTokenRequest,
    account,
    forceRefresh: options?.forceRefresh,
  };

  const tokenPromise = (async (): Promise<string | null> => {
    try {
      const response = await msalInstance.acquireTokenSilent(request);
      return response.accessToken || null;
    } catch (error) {
      if (error instanceof InteractionRequiredAuthError) {
        throw new AuthInteractionRequiredError();
      }

      const isOffline = typeof navigator !== "undefined" && !navigator.onLine;
      if (
        error instanceof AuthError &&
        ([
          BrowserAuthErrorCodes.noNetworkConnectivity,
          BrowserAuthErrorCodes.postRequestFailed,
          BrowserAuthErrorCodes.getRequestFailed,
        ].includes(error.errorCode) ||
          (isOffline && error.errorCode === BrowserAuthErrorCodes.timedOut))
      ) {
        throw new NetworkError(
          isOffline
            ? "You appear to be offline. Reconnect to renew your sign-in."
            : "Unable to renew your sign-in. Check your connection and try again.",
          { isOffline, cause: error },
        );
      }

      throw error;
    }
  })();

  const clear = () => {
    if (inFlightTokenRequests.get(key) === tokenPromise) {
      inFlightTokenRequests.delete(key);
    }
  };
  inFlightTokenRequests.set(key, tokenPromise);
  void tokenPromise.then(clear, clear);

  return tokenPromise;
}
