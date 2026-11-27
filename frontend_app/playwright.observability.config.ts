import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  testMatch: "observability.spec.ts",
  timeout: 45000,
  workers: 1,
  reporter: "list",
  use: { ...devices["Desktop Chrome"], baseURL: "http://localhost:3107" },
  webServer: {
    command: "pnpm exec vite --port 3107 --strictPort",
    url: "http://localhost:3107",
    reuseExistingServer: false,
    timeout: 60000,
  },
});
