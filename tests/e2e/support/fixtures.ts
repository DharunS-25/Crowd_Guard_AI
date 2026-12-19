import { test as base, expect, type Page } from "@playwright/test";

import { FakeCrowdGuardHarness, type FakeHarnessOptions } from "./fake-crowdguard";

type HarnessFactory = (options?: FakeHarnessOptions) => Promise<FakeCrowdGuardHarness>;
type TestFixtures = { crowdguard: HarnessFactory };

export const test = base.extend<TestFixtures>({
  crowdguard: async ({ page }, use) => {
    let harness: FakeCrowdGuardHarness | undefined;
    const createHarness: HarnessFactory = async (options) => {
      if (harness) throw new Error("Each browser test uses one fresh CrowdGuard harness.");
      harness = new FakeCrowdGuardHarness(options);
      await harness.install(page);
      await page.goto("/");
      return harness;
    };

    try {
      await use(createHarness);
    } finally {
      if (harness) await harness.cleanupUnfinished(page);
    }
  },
});

export { expect };

export async function setVideo(page: Page, name: string, bytes?: Buffer): Promise<Buffer> {
  const buffer = bytes ?? await readFixture(name);
  await page.locator("#video-file").setInputFiles({ name, mimeType: "video/mp4", buffer });
  await page.getByRole("checkbox", { name: "I am authorized to upload and analyze this video." }).check();
  return buffer;
}

export async function upload(page: Page, name: string, buttonName: "Upload video" | "Resume upload" = "Upload video", bytes?: Buffer): Promise<Buffer> {
  const buffer = await setVideo(page, name, bytes);
  await page.getByRole("button", { name: buttonName, exact: true }).click();
  return buffer;
}

export async function uploadAndReady(page: Page, name = "tiny.mp4", bytes?: Buffer): Promise<Buffer> {
  const buffer = await upload(page, name, "Upload video", bytes);
  await expect(page.getByRole("heading", { name: "Draw analysis zones" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Extracted video frame for zone mapping" })).toBeVisible();
  return buffer;
}

export async function drawZones(page: Page, zoneIds: string[]): Promise<void> {
  const canvas = page.getByRole("application", { name: "Zone drawing canvas" });
  for (const [index, zoneId] of zoneIds.entries()) {
    const bounds = await canvas.boundingBox();
    if (!bounds) throw new Error("Zone canvas is not visible.");
    await page.locator("#zone-id").fill(zoneId);
    for (const [x, y] of [[0.2, 0.2], [0.75, 0.24], [0.48, 0.76]]) {
      await canvas.click({ position: { x: bounds.width * x, y: bounds.height * y } });
    }
    await page.getByRole("button", { name: "Save zone" }).click();
    await expect(page.getByRole("list", { name: "Saved zones" })).toContainText(zoneId);
    if (index + 1 < zoneIds.length) await expect(page.locator("#zone-id")).toHaveValue(`zone-${index + 2}`);
  }
}

export async function startAnalysis(page: Page, zoneIds = ["ZoneA"]): Promise<void> {
  await queueAnalysis(page, zoneIds);
  await expect(page.getByRole("region", { name: "Zone measurements by interval" })).toBeVisible();
}

export async function queueAnalysis(page: Page, zoneIds = ["ZoneA"]): Promise<void> {
  await drawZones(page, zoneIds);
  await page.getByRole("button", { name: /Start analysis/ }).click();
}

async function readFixture(name: string): Promise<Buffer> {
  const fixtureDir = process.env.CROWDGUARD_E2E_FIXTURES;
  if (!fixtureDir) throw new Error("E2E video fixtures have not been generated.");
  const { readFile } = await import("node:fs/promises");
  const { join } = await import("node:path");
  return readFile(join(fixtureDir, name));
}
