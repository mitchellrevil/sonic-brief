import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { build, loadConfigFromFile } from "vite";

test("production minification drops logging/debuggers and keeps private source maps", async () => {
  const directory = await mkdtemp(join(tmpdir(), "sonic-minification-"));
  try {
    const input = join(directory, "probe.js");
    await writeFile(input,
      "globalThis.probe = () => { console.log(sideEffect()); debugger; return 42; };",
    );
    const loaded = await loadConfigFromFile(
      { command: "build", mode: "production" },
      fileURLToPath(new URL("../vite.config.js", import.meta.url)),
    );
    const result = await build({
      configFile: false,
      root: directory,
      logLevel: "silent",
      build: {
        ...loaded.config.build,
        write: false,
        rollupOptions: {
          input,
          output: loaded.config.build.rollupOptions.output,
        },
      },
    });
    const outputs = (Array.isArray(result) ? result : [result]).flatMap((item) => item.output);
    const code = outputs.filter((item) => item.type === "chunk").map((item) => item.code).join("\n");
    assert.doesNotMatch(code, /console\.|debugger|sourceMappingURL/);
    assert.ok(outputs.some((item) => item.type === "asset" && item.fileName.endsWith(".map")));
    const context = { sideEffect: () => { throw new Error("Removed log arguments must not execute"); } };
    runInNewContext(code, context);
    assert.equal(context.probe(), 42);
  } finally {
    const target = resolve(directory);
    assert.equal(dirname(target), resolve(tmpdir()));
    assert.ok(basename(target).startsWith("sonic-minification-"));
    await rm(target, { recursive: true, force: true });
  }
});
