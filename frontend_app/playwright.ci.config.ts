import { defineConfig } from "@playwright/test";

import regressionsConfig from "./playwright.regressions.config";

// Share one Vite/API startup and run independent files on two workers.
// Keep tests within each file serial: the API session tests reset shared state.
export default defineConfig(regressionsConfig, {
  workers: 2,
  fullyParallel: false,
  reporter: [["list"], ["html", { outputFolder: "playwright-report/ci", open: "never" }]],
  use: {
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
});
