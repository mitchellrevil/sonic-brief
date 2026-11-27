// User-directory capabilities. Screen composition lives in workflows/user-management.
export { fetchUserById, fetchUserByEmail, exportUsersCSV } from "./data/api";
export type { User, UserSearchResult, SupportContact } from "./data/api";
export { getUserQuery, getUsersInfiniteQuery, getSupportContactsQuery, getUsersTotalQuery } from "./data/queries";
export { useUserSearch, useUserDirectoryTotal, useRefreshUserDirectory } from "./data/hooks";
