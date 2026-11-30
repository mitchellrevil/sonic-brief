import { defineConfig, devices } from "@playwright/test";

const baseURL = "http://127.0.0.1:3112";

export default defineConfig({
  testDir: ".",
  testMatch: [
    "analytics-explorer.spec.ts",
    "observability.spec.ts",
    "recording-drafts.spec.ts",
    "recording-storage-migration.spec.ts",
    "upload-completion-recovery.spec.ts",
    "upload-sync-lock.spec.ts",
  ],
  timeout: 90_000,
  workers: 1,
  reporter: "list",
  use: { ...devices["Desktop Chrome"], baseURL },
  webServer: {
    command: "node node_modules/vite/bin/vite.js --config vite.browser.config.ts --host 127.0.0.1 --port 3112 --strictPort",
    cwd: "..",
    url: baseURL,
    env: { VITE_API_URL: "", VITE_CLIENT_ID: "", VITE_ENTRA_API_SCOPE: "" },
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
