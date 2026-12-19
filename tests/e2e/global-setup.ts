import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

async function globalSetup(): Promise<void> {
  const fixtureDir = mkdtempSync(join(resolve(tmpdir()), "crowdguard-e2e-"));
  const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
  const venvPython = resolve(repoRoot, ".venv", "Scripts", "python.exe");
  const python = process.env.PYTHON || (existsSync(venvPython) ? venvPython : "python");
  const generator = resolve(repoRoot, "tests", "fixtures", "generate_videos.py");
  execFileSync(python, [generator, fixtureDir], { stdio: "inherit" });
  process.env.CROWDGUARD_E2E_FIXTURES = fixtureDir;
}

export default globalSetup;
