import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e', testMatch: 'upload-completion-recovery.spec.ts', workers: 1,
  timeout: 60_000, reporter: 'list',
  use: { baseURL: 'http://localhost:45154', browserName: 'chromium' },
  webServer: {
    command: 'node node_modules/vite/bin/vite.js --port 45154 --strictPort',
    url: 'http://localhost:45154', timeout: 120_000,
  },
});
