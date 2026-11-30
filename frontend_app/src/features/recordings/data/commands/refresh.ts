import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { recordingsKeys } from "../keys";

/** Consumers request a refresh without knowing the recording cache layout. */
export function useRefreshRecordings() {
  const client = useQueryClient();
  return useCallback(() => client.invalidateQueries({ queryKey: recordingsKeys.base(), refetchType: "active" }), [client]);
}
