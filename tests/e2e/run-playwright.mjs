import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";

process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(tmpdir(), "crowdguard-playwright-browsers");
process.env.CROWDGUARD_E2E_OUTPUT ??= resolve(tmpdir(), "crowdguard-e2e-results");

const e2eDir = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(e2eDir, "../..");
const executable = resolve(e2eDir, "node_modules", ".bin", process.platform === "win32" ? "playwright.cmd" : "playwright");
const configArgs = ["test", "-c", "tests/e2e/playwright.config.ts"];
const forwardedArgs = process.argv.slice(2);
const args = forwardedArgs[0] === "test"
  ? forwardedArgs
  : [...configArgs, ...forwardedArgs];
const result = spawnSync(executable, args, {
  cwd: repoRoot,
  env: process.env,
  stdio: "inherit",
  shell: process.platform === "win32",
});
process.exit(result.status ?? 1);
