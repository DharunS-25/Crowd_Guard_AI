import { existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, relative, resolve, sep } from "node:path";

async function globalTeardown(): Promise<void> {
  const fixtureDir = process.env.CROWDGUARD_E2E_FIXTURES;
  if (!fixtureDir) return;
  const resolvedFixtureDir = resolve(fixtureDir);
  const tempRoot = resolve(tmpdir());
  const rel = relative(tempRoot, resolvedFixtureDir);
  if (rel.startsWith(`..${sep}`) || rel === ".." || !basename(resolvedFixtureDir).startsWith("crowdguard-e2e-")) {
    throw new Error("Refusing to remove an E2E fixture directory outside the generated temp root.");
  }
  if (existsSync(resolvedFixtureDir)) rmSync(resolvedFixtureDir, { recursive: true, force: true });
}

export default globalTeardown;
