import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { usersKeys } from "./keys";
import { getUsersTotalQuery } from "./queries";
import { searchUsers } from "@/features/users/data/api";

export function useUserSearch(searchQuery: string, enabled: boolean = true) {
  return useInfiniteQuery({
    queryKey: usersKeys.search(searchQuery),
    queryFn: ({ pageParam = 0 }) => searchUsers(searchQuery, 20, pageParam),
    getNextPageParam: (lastPage) => {
      if (lastPage.has_more) {
        return lastPage.offset + lastPage.limit;
      }
      return undefined;
    },
    initialPageParam: 0,
    enabled,
  });
}

export default useUserSearch;

/** Read the directory total; callers can supply an existing analytics total. */
export function useUserDirectoryTotal(businessUnitId?: string, hasFallbackTotal = false) {
  const queryClient = useQueryClient();
  const options = getUsersTotalQuery(businessUnitId);
  const cachedTotal = queryClient.getQueryData(options.queryKey)?.total;
  return useQuery({ ...options, enabled: !hasFallbackTotal && cachedTotal == null });
}

export function useRefreshUserDirectory() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: usersKeys.root() });
}


