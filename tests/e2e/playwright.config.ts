import { createRequire } from "node:module";
import { dirname, resolve } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";

process.env.PLAYWRIGHT_BROWSERS_PATH ??= resolve(tmpdir(), "crowdguard-playwright-browsers");
const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const require = createRequire(import.meta.url);
const { defineConfig, devices } = require("@playwright/test") as typeof import("@playwright/test");

export default defineConfig({
  testDir: "./specs",
  globalSetup: "./global-setup.ts",
  globalTeardown: "./global-teardown.ts",
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: "list",
  outputDir: process.env.CROWDGUARD_E2E_OUTPUT ?? resolve(tmpdir(), "crowdguard-e2e-results"),
  use: {
    ...devices["Desktop Chrome"],
    channel: "chrome",
    baseURL: "http://127.0.0.1:4183",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: process.env.CROWDGUARD_E2E_VIDEO === "off" ? "off" : "retain-on-failure",
  },
  webServer: {
    command: "npm run dev --prefix apps/web -- --host 127.0.0.1 --port 4183 --strictPort",
    cwd: repoRoot,
    url: "http://127.0.0.1:4183",
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
    env: {
      VITE_API_BASE_URL: "http://api.crowdguard.test",
      VITE_OWNER_ID: "owner-a",
    },
  },
});
