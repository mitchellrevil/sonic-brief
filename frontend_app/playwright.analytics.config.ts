import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  testMatch: "analytics-explorer.spec.ts",
  timeout: 45000,
  workers: 1,
  reporter: "list",
  use: { ...devices["Desktop Chrome"], baseURL: "http://localhost:3112" },
  webServer: {
    command: "pnpm exec vite --port 3112 --strictPort",
    url: "http://localhost:3112",
    reuseExistingServer: false,
    timeout: 60000,
  },
});
