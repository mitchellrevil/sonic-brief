/**
 * HTTP Clients for API Communication
 *
 * Provides two axios instances for API communication:
 * - httpClient: Standard API client (goes through Azure Static Web App proxy)
 * - directBackendClient: Direct backend access for large file uploads (bypasses 30MB limit)
 *
 * Both clients share identical auth and error interceptor logic via the shared
 * interceptor factories.
 */
import axios from "axios";
import { apiBaseUrl, directBackendUrl, isSessionDestination } from "./destination";
import { createAuthInterceptor } from "./interceptors/authInterceptor";
import { captureException, newActionId } from "@/lib/telemetry";

// Avoid setting axios baseURL for relative proxy paths so we don't double prefix requests.
const axiosDefaults = {
  baseURL: apiBaseUrl,
  headers: {
    "Content-Type": "application/json",
  },
  withCredentials: true,
};

// Create the main HTTP client
export const httpClient = axios.create({ ...axiosDefaults });

// Direct backend client for large file uploads (bypasses Azure Static Web App's 30MB limit)
// Uses VITE_BACKEND_DIRECT_URL if set, otherwise falls back to VITE_API_URL
export const directBackendClient = axios.create({
  ...axiosDefaults,
  baseURL: directBackendUrl,
});

/**
 * Applies shared interceptors to a client.
 * Each client needs its own auth interceptor instance to retry with the correct client.
 */
function applyInterceptors(client: typeof httpClient): void {
  const authInterceptor = createAuthInterceptor({
    retryClient: client,
    shouldAttachAuth: isSessionDestination,
  });

  client.interceptors.request.use(authInterceptor.request);
  client.interceptors.request.use(config => {
    if (isSessionDestination(config.url, config.baseURL) && !["get", "head", "options"].includes((config.method ?? "get").toLowerCase())) {
      // Axios preserves this configuration across authentication retries.
      config.headers.set("X-Activity-ID", config.headers.get("X-Activity-ID") || newActionId());
    }
    return config;
  });
  client.interceptors.response.use(
    (response) => response,
    authInterceptor.responseError,
  );
  client.interceptors.response.use(response => response, error => {
    if (!axios.isCancel(error)) captureException(error);
    return Promise.reject(error);
  });
}

// Apply identical interceptors to both clients
applyInterceptors(httpClient);
applyInterceptors(directBackendClient);
