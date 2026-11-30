import type { PermissionLevel } from "@/types/permissions";
import type { UserAnalytics } from "@/types/api/user-analytics";
import { httpClient } from "@/shared/api/client/httpClient";
import {
  EXPORT_USERS_API,
  SUPPORT_CONTACTS_API,
  USER_ANALYTICS_API, USER_MANAGEMENT_API 
} from "@/shared/api/constants";

/**
 * Users API Module
 *
 * Provides functions for user management including:
 * - Fetching users with pagination and filters
 * - User CRUD operations
 * - Permission management
 * - User analytics and session data
 * - Export capabilities
 *
 * @module api/users
 *
 * @example
 * ```tsx
 * import {
 *   fetchAllUsersPaginated,
 *   updateUserPermission,
 *   getUserDetails,
 * } from '@/features/users/data/api';
 *
 * const users = await fetchAllUsersPaginated(50, 0);
 * await updateUserPermission('user-123', 'EDITOR');
 * const details = await getUserDetails('user-123');
 * ```
 */

/**
 * User data structure.
 */
export type User = {
  id: string;
  name: string;
  full_name?: string | null;
  email: string;
  permission: PermissionLevel;
  editor_usage_agreement_accepted?: boolean;
  editor_usage_agreement_accepted_at?: string | null;
  transcription_method?: "AZURE_AI_SPEECH" | "GPT4O_AUDIO";
  date?: string;
  business_unit_ids?: Array<string>;
  business_unit_names?: Array<string>;
};

export interface PaginatedUsersResponse {
  users: Array<User>;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  status?: number;
}

/** The only user fields that authenticated support pages may render. */
export interface SupportContact {
  display_name: string;
  email: string;
  business_unit_names: Array<string>;
}

export interface SupportContactsResponse {
  contacts: Array<SupportContact>;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export async function fetchSupportContacts({
  query = "",
  limit = 50,
  offset = 0,
}: {
  query?: string;
  limit?: number;
  offset?: number;
} = {}): Promise<SupportContactsResponse> {
  const response = await httpClient.get(SUPPORT_CONTACTS_API, {
    params: { query, limit, offset },
  });
  const data = response.data;

  if (!Array.isArray(data.contacts) || typeof data.total !== "number") {
    throw new Error("Invalid support contacts response format from server");
  }

  return {
    contacts: data.contacts,
    total: data.total,
    limit: data.limit ?? limit,
    offset: data.offset ?? offset,
    has_more: data.has_more ?? false,
  };
}

export interface UserSearchResult {
  id: string;
  email: string;
  name?: string;
  // API may return either permission or permission_level depending on endpoint
  // Normalize both to the PermissionLevel enum for type safety in the UI
  permission?: PermissionLevel;
  permission_level?: PermissionLevel;
}

export interface UserSearchResponse {
  status: string;
  users: Array<UserSearchResult>;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface UserDetails {
  id: string;
  email: string;
  full_name: string | null;
  permission: string;
  source: string;
  microsoft_oid: string | null;
  tenant_id: string | null;
  created_at: string;
  last_login: string | null;
  is_active: boolean;
  permission_changed_at: string;
  permission_changed_by: string;
  permission_history: Array<{
    old_permission: string;
    new_permission: string;
    changed_at: string;
    changed_by: string;
  }>;
  updated_at: string;
  analytics?: UserAnalytics["analytics"];
}

/**
 * Fetches all users (non-paginated).
 *
 * @returns {Promise<Array<User>>} All users
 *
 * @throws {ApiError} When the request fails
 * @throws {Error} When response format is invalid
 *
 * @example
 * ```tsx
 * import { fetchAllUsers } from '@/features/users/data/api';
 *
 * const users = await fetchAllUsers();
 * const emails = users.map((u) => u.email);
 * ```
 */
export async function fetchAllUsers(): Promise<Array<User>> {
  const response = await httpClient.get(USER_MANAGEMENT_API);
  const data = response.data;

  if (data.status === 200 && Array.isArray(data.users)) {
    return data.users;
  } else if (Array.isArray(data)) {
    return data;
  } else {
    throw new Error("Invalid response format from server");
  }
}

/**
 * Fetches users with pagination.
 *
 * @param {number} [limit=50] - Maximum items per page
 * @param {number} [offset=0] - Starting offset
 *
 * @returns {Promise<PaginatedUsersResponse>} Paginated users response
 *
 * @throws {ApiError} When the request fails
 *
 * @example
 * ```tsx
 * import { fetchAllUsersPaginated } from '@/features/users/data/api';
 *
 * const page1 = await fetchAllUsersPaginated(25, 0);
 * console.log(`Total users: ${page1.total}`);
 * console.log(`Has more: ${page1.has_more}`);
 * ```
 */
export async function fetchAllUsersPaginated(
  limit: number = 50,
  offset: number = 0
): Promise<PaginatedUsersResponse> {
  const response = await httpClient.get(USER_MANAGEMENT_API, {
    params: { limit, offset },
  });
  const data = response.data;

  if (data.users && typeof data.total === "number") {
    return {
      users: Array.isArray(data.users) ? data.users : [],
      total: data.total,
      limit: data.limit || limit,
      offset: data.offset || offset,
      has_more: data.has_more !== undefined ? data.has_more : false,
      status: data.status,
    };
  }

  throw new Error("Invalid paginated response format from server");
}

export async function fetchUserByEmail(email: string): Promise<User> {
  const response = await httpClient.get(`${USER_MANAGEMENT_API}/by-email`, {
    params: { email },
  });
  const data = response.data;

  if (data.status !== 200) {
    throw new Error(data.message || "Failed to fetch user by email");
  }
  return data.user;
}

export async function fetchUserById(userId: string): Promise<User> {
  const response = await httpClient.get(`${USER_MANAGEMENT_API}/${userId}`);
  const data = response.data;

  if (data.status !== 200) {
    throw new Error(data.message || "Failed to fetch user");
  }
  return data.user;
}

export async function deleteUser(userId: string): Promise<{ status: number; message: string; data?: any }> {
  const response = await httpClient.delete(`${USER_MANAGEMENT_API}/${userId}`);
  return response.data;
}

/**
 * Updates a user's permission level.
 *
 * @param {string} userId - User to update
 * @param {PermissionLevel} permission - New permission level
 *
 * @returns {Promise<User>} Updated user
 *
 * @throws {ApiError} When the update fails
 *
 * @example
 * ```tsx
 * import { updateUserPermission } from '@/features/users/data/api';
 * import { PermissionLevel } from '@/types/permissions';
 *
 * await updateUserPermission('user-123', PermissionLevel.EDITOR);
 * ```
 */
export async function updateUserPermission(userId: string, permission: PermissionLevel): Promise<User> {
  const response = await httpClient.patch(`${USER_MANAGEMENT_API}/${userId}`, {
    permission,
  });
  return response.data;
}

export interface EditorUsageAgreementState {
  editor_usage_agreement_accepted: boolean;
  editor_usage_agreement_accepted_at: string | null;
}

export async function resetEditorUsageAgreement(
  userId: string,
): Promise<EditorUsageAgreementState> {
  const response = await httpClient.post<{
    data?: EditorUsageAgreementState | null;
  }>(
    `${USER_MANAGEMENT_API}/${encodeURIComponent(userId)}/editor-usage-agreement/reset`,
  );
  const agreement = response.data.data;

  if (
    !agreement ||
    agreement.editor_usage_agreement_accepted !== false ||
    agreement.editor_usage_agreement_accepted_at !== null
  ) {
    throw new Error("Invalid agreement reset response from server");
  }

  return agreement;
}

export async function changeUserPassword(userId: string, newPassword: string): Promise<{ status: number; message: string }> {
  const response = await httpClient.patch(`${USER_MANAGEMENT_API}/${userId}/password`, {
    new_password: newPassword,
  });
  return response.data;
}

export async function updateUserTranscriptionMethod(
  userId: string,
  transcriptionMethod: "AZURE_AI_SPEECH" | "GPT4O_AUDIO"
): Promise<{ status: number; message: string; data: { user_id: string; transcription_method: string; updated_at: string } }> {
  const response = await httpClient.patch(`${USER_MANAGEMENT_API}/${userId}/transcription-method`, {
    transcription_method: transcriptionMethod,
  });
  return response.data;
}

export async function searchUsers(query: string = "", limit: number = 20, offset: number = 0): Promise<UserSearchResponse> {
  const response = await httpClient.get(`${USER_MANAGEMENT_API}/search`, {
    params: { query, limit, offset },
  });
  return response.data;
}

/**
 * Fetches detailed user information with optional analytics.
 *
 * @param {string} userId - User to fetch
 * @param {boolean} [includeAnalytics=true] - Include analytics data
 *
 * @returns {Promise<UserDetails>} Detailed user information
 *
 * @throws {ApiError} When the request fails
 *
 * @example
 * ```tsx
 * import { getUserDetails } from '@/features/users/data/api';
 *
 * const details = await getUserDetails('user-123', true);
 * console.log(`Last login: ${details.last_login}`);
 * console.log(`Permission history: ${details.permission_history.length} changes`);
 * ```
 */
export async function getUserDetails(userId: string, includeAnalytics: boolean = true): Promise<UserDetails> {
  const response = await httpClient.get(`${USER_MANAGEMENT_API}/${userId}/details`, {
    params: { include_analytics: includeAnalytics },
  });
  return response.data;
}

/**
 * Exports users to a CSV file.
 *
 * @param {Object} [filters] - Filter options
 * @param {string} [filters.query] - Search by user name or email
 * @param {string} [filters.permission] - Filter by permission level
 * @param {boolean} [filters.is_active] - Filter by active status
 * @param {Object} [filters.date_range] - Filter by date range
 *
 * @returns {Promise<Blob>} CSV file as Blob
 *
 * @throws {ApiError} When export fails
 *
 * @example
 * ```tsx
 * import { exportUsersCSV } from '@/features/users/data/api';
 *
 * const blob = await exportUsersCSV({ permission: 'ADMIN' });
 * const url = URL.createObjectURL(blob);
 * // Trigger download...
 * ```
 */
export async function exportUsersCSV(filters?: {
  query?: string;
  permission?: string;
  is_active?: boolean;
  date_range?: { start: string; end: string };
}): Promise<Blob> {
  const response = await httpClient.post(`${EXPORT_USERS_API}/csv`, { filters }, {
    responseType: 'blob'
  });
  return response.data;
}

export async function exportUserDetailsPDF(userId: string, includeAnalytics: boolean = true, days: number = 30): Promise<Blob> {
  const response = await httpClient.get(`${EXPORT_USERS_API}/${userId}/pdf`, {
    params: { include_analytics: includeAnalytics, days },
    responseType: 'blob'
  });
  return response.data;
}


export interface UserAuditLogRecord {
  id: string;
  timestamp: string | null;
  event_type: string;
  resource_type?: string;
  resource_id?: string;
  metadata?: Record<string, any>;
}

export interface UserAuditLogsResponse {
  user_id: string;
  period_days: number;
  start_date: string;
  end_date: string;
  records: Array<UserAuditLogRecord>;
}

export async function getUserAuditLogs(userId: string, days: number = 30): Promise<UserAuditLogsResponse> {
  const response = await httpClient.get(`${USER_ANALYTICS_API}/${userId}/detailed-sessions`, {
    params: { days, include_audit: true },
  });
  return response.data;
}



