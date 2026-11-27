import { defineConfig } from '@playwright/test';

// Real IndexedDB and Web Locks across tabs, without a backend or signed-in service account.
export default defineConfig({
  testDir: './e2e',
  testMatch: ['upload-sync-lock.spec.ts', 'recording-storage-migration.spec.ts'],
  workers: 1,
  timeout: 90_000,
  reporter: 'list',
  use: { baseURL: 'http://localhost:45150', browserName: 'chromium' },
  webServer: {
    command: 'node node_modules/vite/bin/vite.js --port 45150 --strictPort',
    url: 'http://localhost:45150',
    timeout: 120_000,
  },
});
