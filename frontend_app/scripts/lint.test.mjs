import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

test("typed lint rechecks an unchanged consumer when an imported type changes", async () => {
  const directory = await mkdtemp(join(tmpdir(), "sonic-typed-lint-"));
  try {
    const require = createRequire(import.meta.url);
    const config = pathToFileURL(require.resolve("@tanstack/eslint-config")).href;
    await writeFile(join(directory, "eslint.config.mjs"),
      `import { tanstackConfig } from ${JSON.stringify(config)}; export default tanstackConfig;`);
    await writeFile(join(directory, "tsconfig.json"), JSON.stringify({
      compilerOptions: {
        strict: true, module: "ESNext", moduleResolution: "bundler",
        types: [], lib: ["ES2022"], skipLibCheck: true,
      },
      include: ["*.ts"],
    }));
    const provider = join(directory, "provider.ts");
    await writeFile(provider, 'export function value(): unknown { return "ok"; }');
    await writeFile(join(directory, "consumer.ts"),
      'import { value } from "./provider";\n\nexport const result = value() as string;');
    const run = () => spawnSync(process.execPath, [
      fileURLToPath(new URL("./lint.mjs", import.meta.url)), "consumer.ts",
    ], { cwd: directory, encoding: "utf8" });
    const cold = run();
    assert.equal(cold.status, 0, cold.stdout + cold.stderr);
    const marker = join(directory, ".cache/checks/eslint-inputs.json");
    const initialFingerprint = await readFile(marker, "utf8");
    const warm = run();
    assert.equal(warm.status, 0, warm.stdout + warm.stderr);
    assert.equal(await readFile(marker, "utf8"), initialFingerprint);

    // Only the imported file changes; the consumer now has a redundant assertion.
    await writeFile(provider, 'export function value(): string { return "ok"; }');
    const changed = run();
    assert.equal(changed.status, 1, changed.stdout + changed.stderr);
    assert.match(changed.stdout, /no-unnecessary-type-assertion/);
    // A failed check cannot certify the new inputs for cache reuse.
    assert.equal(await readFile(marker, "utf8"), initialFingerprint);
  } finally {
    const target = resolve(directory);
    assert.equal(dirname(target), resolve(tmpdir()));
    assert.ok(basename(target).startsWith("sonic-typed-lint-"));
    await rm(target, { recursive: true, force: true });
  }
});
