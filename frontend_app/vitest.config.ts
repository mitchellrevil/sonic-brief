import { resolve } from "node:path";
import { defineConfig } from "vitest/config";
import viteReact from "@vitejs/plugin-react";

// These suites exercise contracts and pure data logic, without browser globals.
// Keep new/unclassified suites in the DOM project until their dependencies are reviewed.
const nodeTests = [
  // The interceptor suite supplies its own window/storage and uses native Web APIs.
  "src/tests/api/httpClient.test.ts",
  "src/tests/shared/form-definition.schema.test.ts",
  "src/tests/lib/{themes,date-utils,display-name-utils,transcription-parser,error,utils}.test.ts",
  "src/tests/{api-types,query-key-factories,upload-timeout}.test.ts",
  "src/tests/components/{app-sidebar-permissions,lazy/document-viewer-attempts,shared/FormValidator,chat/ag-ui-stream}.test.ts",
  "src/tests/config/inferenceConfig.test.ts",
  "src/tests/features/analytics/ui/{activity-presentation,analytics-insights}.test.ts",
  "src/tests/features/prompt-management/{lib/prompt-metadata,lib/prompt-file,state/permissions,ui/inference-settings-flags,prompt-agent}.test.ts",
  "src/tests/features/uploads/recording/talking-point-navigation.test.ts",
];

export default defineConfig({
  plugins: [viteReact()],
  test: {
    env: { VITE_API_URL: "" },
    server: {
      deps: {
        inline: ["msw", "@mswjs/interceptors"],
      },
    },
    globals: true,
    testTimeout: 15_000,
    projects: [
      {
        extends: true,
        test: {
          name: "node",
          environment: "node",
          include: nodeTests,
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          environment: "jsdom",
          // Reuse jsdom's implementation, with a fresh VM/window per file.
          pool: "vmThreads",
          vmMemoryLimit: "512MB",
          setupFiles: ["./src/tests/setup.ts"],
          include: ["src/**/*.test.{ts,tsx}"],
          exclude: nodeTests,
        },
      },
    ],
    coverage: {
      provider: "v8",
      reporter: ["json", "text", "html"],
      reportsDirectory: "./coverage",
      thresholds: {
        statements: 70,
        branches: 60,
        functions: 70,
        lines: 70,
      },
      exclude: [
        "node_modules/**",
        "dist/**",
        "e2e/**",
        "**/*.d.ts",
        "**/*.test.{ts,tsx}",
        "**/tests/**",
        "src/routeTree.gen.ts",
      ],
    },
  },
  resolve: {
    alias: {
      "@": resolve(__dirname, "./src"),
    },
  },
});
