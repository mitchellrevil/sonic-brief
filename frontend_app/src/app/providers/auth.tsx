import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { authSessionQueryKey } from "@/shared/session/data/queries";
import { subscribeToAuthSessionInvalidated } from "@/shared/session/lib/auth-events";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();

  useEffect(() => {
    return subscribeToAuthSessionInvalidated(() => {
      // The session policy clears identity before notifying subscribers.
      queryClient.cancelQueries().catch(() => undefined);
      queryClient.removeQueries({
        predicate: (query) => query.queryKey[0] !== "auth",
      });
      queryClient.setQueryData(authSessionQueryKey, null);
    });
  }, [queryClient]);

  return <>{children}</>;
}
