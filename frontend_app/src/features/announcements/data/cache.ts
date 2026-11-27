import { announcementKeys } from "./keys";
import type { QueryClient } from "@tanstack/react-query";


export function refreshAnnouncements(client: QueryClient): Promise<void> {
  return client.invalidateQueries({ queryKey: announcementKeys.list() });
}
