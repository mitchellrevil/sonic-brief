import { defineConfig, devices } from "@playwright/test";

// Share one Vite/API startup and run independent files on two workers.
// Keep tests within each file serial: the API session tests reset shared state.
export default defineConfig({
  testDir: "./e2e",
  workers: 2,
  fullyParallel: false,
  reporter: [["list"], ["html", { outputFolder: "playwright-report/ci", open: "never" }]],
  use: {
    ...devices["Desktop Chrome"],
    baseURL: "http://127.0.0.1:3111",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  testMatch: [
    "observability.spec.ts",
    "analytics-explorer.spec.ts",
    "recording-rename.spec.ts",
    "recording-storage-migration.spec.ts",
    "upload-completion-recovery.spec.ts",
    "upload-sync-lock.spec.ts",
    "dependency-regressions.spec.ts",
  ],
  timeout: 90_000,
  webServer: [
    {
      command: `"${process.env.E2E_PYTHON || "python"}" -m uvicorn tests.e2e_app:create_test_app --factory --host 127.0.0.1 --port 8111`,
      cwd: "../backend_app",
      url: "http://127.0.0.1:8111/health/live",
      env: { TESTING: "true", SONIC_DIAGNOSTICS_ENABLED: "false", SONIC_ADOPTION_ENABLED: "false" },
      timeout: 60_000,
    },
    {
      command: "node node_modules/vite/bin/vite.js --config vite.browser.config.ts --port 3111 --strictPort --host 127.0.0.1",
      url: "http://127.0.0.1:3111",
      env: { VITE_API_URL: "http://127.0.0.1:8111", VITE_CLIENT_ID: "", VITE_ENTRA_API_SCOPE: "" },
      timeout: 60_000,
    },
  ],
});
