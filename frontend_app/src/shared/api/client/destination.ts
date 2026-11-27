function configuredUrl(value: unknown): string | undefined {
  return typeof value === "string" ? value.trim() || undefined : undefined;
}

const rawApiBaseUrl = configuredUrl(import.meta.env.VITE_API_URL);
const absoluteBaseUrlPattern = /^[a-z][a-z0-9+.-]*:\/\//i;

// Relative proxy paths are already present in API constants; do not prefix twice.
export const apiBaseUrl = rawApiBaseUrl && (absoluteBaseUrlPattern.test(rawApiBaseUrl) || rawApiBaseUrl.startsWith("//"))
  ? rawApiBaseUrl
  : undefined;
export const directBackendUrl = configuredUrl(import.meta.env.VITE_BACKEND_DIRECT_URL) || apiBaseUrl;

/** Shared destination policy for bearer attachment and 401 recovery. */
export function isSessionDestination(url?: string, baseURL?: string): boolean {
  try {
    const currentOrigin = typeof window !== "undefined" ? window.location.origin : "http://localhost";
    const base = new URL(baseURL || currentOrigin, currentOrigin);
    const resolved = new URL(url || "", base);
    if (!["http:", "https:"].includes(resolved.protocol)) return false;
    const allowedOrigins = new Set([currentOrigin]);
    for (const configured of [apiBaseUrl, directBackendUrl]) {
      if (configured) allowedOrigins.add(new URL(configured, currentOrigin).origin);
    }
    return allowedOrigins.has(resolved.origin);
  } catch {
    return false;
  }
}
