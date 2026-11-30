type RuntimeConfig = {
  clientId?: string;
  tenantId?: string;
  apiScope?: string;
  links?: {
    helpDocumentation?: string;
    supportRequest?: string;
  };
  telemetry?: {
    connectionString?: string;
    adoptionEnabled?: boolean;
    diagnosticsEnabled?: boolean;
    environment?: string;
    release?: string;
    apiOrigins?: Array<string>;
  };
  features?: {
    teamsRecordings?: boolean;
  };
};

declare global {
  interface Window {
    __SONIC_BRIEF_CONFIG__?: RuntimeConfig;
  }
}

export function getRuntimeConfig() {
  return typeof window !== "undefined"
    ? window.__SONIC_BRIEF_CONFIG__
    : undefined;
}

export function isTeamsRecordingsEnabled(): boolean {
  return (
    getRuntimeConfig()?.features?.teamsRecordings ??
    import.meta.env.VITE_ENABLE_TEAMS_RECORDINGS === "true"
  );
}
