import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import { mkdir, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { resolve } from "node:path";

// Typed rules depend on other files' types. Invalidate the entire result cache
// whenever any source/configuration input changes, not just the edited file.
const ignoredDirectories = new Set([
  "node_modules", ".git", ".cache", "dist", "dev-dist", "coverage",
  "htmlcov", "playwright-report", "test-results",
]);
const inputExtensions = /\.(?:[cm]?[jt]sx?|vue|json|ya?ml)$/;

async function fingerprint(directory, hash) {
  const entries = await readdir(directory, { withFileTypes: true });
  entries.sort((left, right) => left.name.localeCompare(right.name));
  for (const entry of entries) {
    const path = resolve(directory, entry.name);
    if (entry.isDirectory() && !ignoredDirectories.has(entry.name)) {
      await fingerprint(path, hash);
    } else if (entry.isFile() && inputExtensions.test(entry.name)) {
      // Use relative names so the same checkout can reuse results on another agent.
      hash.update(path.slice(process.cwd().length)).update("\0");
      hash.update(await readFile(path)).update("\0");
    }
  }
}

const args = process.argv.slice(2);
const cacheDirectory = resolve(".cache/checks");
await mkdir(cacheDirectory, { recursive: true });
const hash = createHash("sha256").update(process.version);
await fingerprint(process.cwd(), hash);
const current = hash.digest("hex");
const fingerprintFile = resolve(cacheDirectory, "eslint-inputs.json");
const cacheFile = resolve(cacheDirectory, "eslint.cache");
let previous;
try {
  previous = JSON.parse(await readFile(fingerprintFile, "utf8"));
} catch {
  // Missing/invalid metadata always causes a full typed lint run.
}
if (previous !== current) await rm(cacheFile, { force: true });

// Keep the normal ESLint CLI, including file arguments, formatters and --fix.
const require = createRequire(import.meta.url);
const eslintBin = resolve(require.resolve("eslint/package.json"), "..", "bin/eslint.js");
const result = spawnSync(process.execPath, [
  eslintBin, "--cache", "--cache-strategy", "content",
  "--cache-location", cacheFile, ...args,
], { stdio: "inherit" });
// Publish the input marker only after lint completes. An interrupted run must
// not label an old cache as belonging to the new project inputs.
if (result.status === 0) await writeFile(fingerprintFile, JSON.stringify(current));
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
