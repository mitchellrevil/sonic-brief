import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  testMatch: "recording-storage-migration.spec.ts",
  workers: 1,
  reporter: "list",
  use: { ...devices["Desktop Chrome"], baseURL: "http://127.0.0.1:3112" },
  webServer: {
    command: "node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 3112 --strictPort",
    url: "http://127.0.0.1:3112",
    timeout: 60_000,
  },
});
