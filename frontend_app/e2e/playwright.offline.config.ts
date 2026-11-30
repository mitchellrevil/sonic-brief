import { defineConfig } from "@playwright/test";

const baseURL = "http://localhost:3107";

export default defineConfig({
  testDir: ".",
  testMatch: "offline-templates.spec.ts",
  reporter: "list",
  timeout: 60_000,
  use: { baseURL },
  webServer: {
    command: "node e2e/offline-server.mjs",
    cwd: "..",
    url: baseURL,
    reuseExistingServer: false,
  },
});
