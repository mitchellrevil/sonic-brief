import { notifyAuthSessionInvalidated } from "./lib/auth-events";
import { clearClientSessionState } from "./lib/auth-storage";
import { AuthInteractionRequiredError, getAccessToken } from "./lib/auth-token";

/** MSAL work cannot be cancelled, but its result must not revive a cancelled request. */
export interface SessionSignal {
  readonly aborted: boolean;
  readonly reason?: unknown;
  addEventListener?: AbortSignal["addEventListener"];
  removeEventListener?: AbortSignal["removeEventListener"];
}

export function throwIfSessionCancelled(signal?: SessionSignal): void {
  if (signal?.aborted) {
    throw signal.reason ?? new DOMException("The request was aborted.", "AbortError");
  }
}

function waitForToken(forceRefresh: boolean, signal?: SessionSignal): Promise<string | null> {
  throwIfSessionCancelled(signal);
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal?.reason ?? new DOMException("The request was aborted.", "AbortError"));
    signal?.addEventListener?.("abort", abort, { once: true });
    const finish = () => signal?.removeEventListener?.("abort", abort);
    // Both outcomes are handled even when cancellation wins the race.
    const work = forceRefresh ? getAccessToken({ forceRefresh: true }) : getAccessToken();
    work.then(
      (token) => { finish(); resolve(token); },
      (error: unknown) => { finish(); reject(error); },
    );
  });
}

export function invalidateSession(): void {
  clearClientSessionState();
  notifyAuthSessionInvalidated();
}

export async function getSessionToken(signal?: SessionSignal): Promise<string | null> {
  try {
    const token = await waitForToken(false, signal);
    throwIfSessionCancelled(signal);
    return token;
  } catch (error) {
    throwIfSessionCancelled(signal);
    if (error instanceof AuthInteractionRequiredError) invalidateSession();
    throw error;
  }
}

export type UnauthorizedOutcome =
  | { kind: "retry"; token: string }
  | { kind: "terminal" }
  | { kind: "unreplayable" };

/** Only an intended API's 401 reaches this policy. Transport adapters own replay mechanics. */
export async function recoverUnauthorized(options: {
  retried: boolean;
  replayable: boolean;
  signal?: SessionSignal;
}): Promise<UnauthorizedOutcome> {
  throwIfSessionCancelled(options.signal);
  if (options.retried) {
    invalidateSession();
    return { kind: "terminal" };
  }
  let token: string | null;
  try {
    token = await waitForToken(true, options.signal);
  } catch (error) {
    throwIfSessionCancelled(options.signal);
    if (!(error instanceof AuthInteractionRequiredError)) throw error;
    invalidateSession();
    return { kind: "terminal" };
  }
  throwIfSessionCancelled(options.signal);
  if (!token) {
    invalidateSession();
    return { kind: "terminal" };
  }
  return options.replayable ? { kind: "retry", token } : { kind: "unreplayable" };
}
