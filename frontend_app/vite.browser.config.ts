import { mergeConfig } from "vite";

import applicationConfig from "./vite.config.js";

// Discover harness dependencies before tests start, rather than re-optimising
// and reloading a page midway through an assertion. Keep this cache separate
// from developers' Vite servers, even when node_modules is shared locally.
const harnessEntries = [
  "e2e/harness/*.tsx",
  "e2e/harness/recording-storage.ts",
  "src/lib/telemetry.ts",
  "src/lib/upload-sync-lock.ts",
  "src/features/recordings/data/sync-service.ts",
];

export default mergeConfig(applicationConfig, {
  cacheDir: ".cache/browser-vite",
  optimizeDeps: {
    entries: ["index.html", "auth-redirect.html", ...harnessEntries],
  },
  server: {
    warmup: { clientFiles: ["./src/main.tsx", ...harnessEntries] },
  },
});
