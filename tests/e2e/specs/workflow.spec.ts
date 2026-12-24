import type { Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { test, expect, setVideo, upload, uploadAndReady, drawZones, queueAnalysis } from "../support/fixtures";

async function request(page: Page, path: string, method = "GET", body?: unknown, owner = "owner-a") {
  return page.evaluate(async ({ path, method, body, owner }) => {
    const response = await fetch("http://api.crowdguard.test/api/v1" + path, {
      method,
      headers: { "X-Owner-ID": owner, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    return response.status;
  }, { path, method, body, owner });
}

test("[WF-01] resume and run two recordings concurrently, then isolate their reviews and exports", async ({ page, crowdguard }) => {
  test.setTimeout(90_000);
  const harness = await crowdguard({ blockPart: 3, holdAt: "processing", capacityExample: true, incidentClipCount: 1 });
  const bytes = await setVideo(page, "multi.mp4");
  await page.getByRole("button", { name: "Upload video", exact: true }).click();
  await harness.waitForBlockedPart();
  await expect.poll(() => [1, 2].filter(part => harness.successfulPartPuts.get(part) === 1).length).toBe(2);
  const reload = page.reload();
  harness.interruptBlockedPart();
  await reload;
  await expect(page.getByRole("button", { name: "Resume upload", exact: true })).toBeVisible();
  await upload(page, "multi.mp4", "Resume upload", bytes);
  await expect(page.getByRole("img", { name: "Extracted video frame for zone mapping" })).toBeVisible();
  expect([1, 2, 3].map(part => harness.successfulPartPuts.get(part))).toEqual([1, 1, 1]);
  const first = harness.latestAnalysisId!;
  await queueAnalysis(page, ["ZoneA"]);
  await expect.poll(() => [...harness.sessions.values()][0].status).toBe("processing");

  await page.getByRole("button", { name: "New video", exact: true }).click();
  await uploadAndReady(page, "tiny.mp4");
  await page.getByRole("button", { name: "Automatic layout" }).click();
  await page.getByRole("button", { name: "Preview suggestions" }).click();
  await page.getByRole("button", { name: "Accept suggested zones" }).click();
  await page.getByRole("button", { name: "Start analysis" }).click();
  const second = harness.latestAnalysisId!;
  expect(second).not.toBe(first);
  await expect.poll(() => [...harness.sessions.values()].map(session => session.status)).toEqual(["processing", "processing"]);
  expect(new Set([...harness.sessions.values()].map(session => session.run_id)).size).toBe(2);

  // Derive the simulated monitor response from the two actual fake API sessions.
  await page.route("**/api/v1/monitor", route => {
    const jobs = [...harness.sessions.values()].filter(session => session.status === "processing").map(session => {
      const zone_id = session.zoneIds[0];
      const isFirst = session.analysis_id === first;
      return {
        analysis_id: session.analysis_id, display_name: session.display_name,
        stage: "decode_detect_track", progress: 0.64, lease_active: true,
        snapshot: {
          run_id: session.run_id, policy: "fixture", frame_s: 2, window_end_s: 2,
          jpeg: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
          zones: [{ zone_id, level: isFirst ? "HIGH" : "MEDIUM", people: 6, capacity: 7, density: null, reasons: [],
            capacity_outlook: isFirst ? { version: "capacity.v1", state: "approaching", eta_s: 1, rising_pairs: 6, rate_per_s: 1, horizon_s: 3 } : { version: "capacity.v1", state: "warming_up" } }],
          events: [{ sequence: 1, end_s: 1, zone_id, level: isFirst ? "HIGH" : "MEDIUM",
            emitted_at_ms: Date.now(), previous_level: "LOW", people: 5, capacity: 7, density: null, matched_signals: [] }],
        },
      };
    });
    return route.fulfill({ json: { queued: 0, jobs }, headers: {
      "Access-Control-Allow-Origin": process.env.CROWDGUARD_E2E_APP_ORIGIN ?? "http://127.0.0.1:4183",
      "Access-Control-Allow-Headers": "X-Owner-ID",
    } });
  });
  await page.getByRole("link", { name: "Live", exact: true }).click();
  await expect(page.locator(".live-feed")).toHaveCount(2);
  const firstFeed = page.getByRole("article", { name: "multi.mp4" });
  const secondFeed = page.getByRole("article", { name: "tiny.mp4" });
  await expect(firstFeed).toContainText("ZoneA · Approaching capacity");
  await expect(secondFeed).toContainText("auto-1");
  await expect(secondFeed).not.toContainText("ZoneA");
  await page.evaluate(() => {
    AudioContext.prototype.resume = () => Promise.reject(new Error("Fixture audio permission denied"));
  });
  await page.getByRole("button", { name: "Enable alert sound" }).click();
  await expect(page.getByText(/Audio unavailable. Text alerts remain on screen/)).toBeVisible();
  await expect(firstFeed).toContainText("High");
  await expect(secondFeed).toContainText("Caution");

  harness.advanceStatus(first, "completed");
  harness.advanceStatus(second, "completed");
  await expect(page.getByText("No videos processing")).toBeVisible();
  for (const [id, name, zone, note] of [
    [first, "multi.mp4", "ZoneA", "Review first entrance"],
    [second, "tiny.mp4", "auto-1", "Review second entrance"],
  ]) {
    await page.getByRole("link", { name: "Videos", exact: true }).click();
    await page.locator(".ready-video-card").filter({ has: page.getByRole("heading", { name, exact: true }) })
      .getByRole("link", { name: "Watch video" }).click();
    const result = page.locator(".results-card");
    await expect(result).toContainText(id + "-run-1");
    const player = page.locator("#annotated-video");
    await expect.poll(() => player.evaluate((video: HTMLVideoElement) => video.readyState)).toBeGreaterThan(0);
    const queue = page.locator(".incident-queue");
    await queue.locator("summary").click();
    await expect(queue.getByLabel("Operator note")).toHaveValue("");
    await queue.getByRole("button", { name: "Replay incident" }).click();
    await expect(page.locator(".select-label select")).toHaveValue(zone);
    await queue.getByLabel("Operator note").fill(note);
    await queue.getByLabel("Review status").selectOption("reviewed");
    await queue.getByText("Save review").click();
    await expect(queue).toContainText("Review saved");
    const handoffDownload = page.waitForEvent("download");
    await queue.getByText("Download handoff").click();
    const handoff = await readFile(await (await handoffDownload).path(), "utf8");
    expect(handoff).toContain(note);
    expect(handoff).not.toContain(id === first ? "Review second entrance" : "Review first entrance");
    await result.getByText(/Risk highlights \(/).click();
    const clipDownload = page.waitForEvent("download");
    await result.getByRole("button", { name: "Download 1 incident clip (ZIP)" }).click();
    const clip = await clipDownload;
    expect(clip.suggestedFilename()).toContain("incident_clips.zip");
    expect(await readFile(await clip.path(), "utf8")).toContain("analysis=" + id);
    const prior = harness.signedUrls.length;
    expect(await request(page, "/analyses/" + id + "/artifacts/incident_clips.zip", "GET", undefined, "owner-b")).toBe(404);
    expect(await request(page, "/analyses/" + id + "/incident-reviews", "GET", undefined, "owner-b")).toBe(404);
    expect(await request(page, "/analyses/" + id + "/incident-reviews", "POST", {
      run_id: id + "-run-1", window_index: 0, revision: 1, zone_id: zone, status: "open", note: "foreign edit",
    }, "owner-b")).toBe(404);
    expect(harness.signedUrls).toHaveLength(prior);
  }
  expect(harness.auditRows.filter(row => row.event === "analysis.started")).toHaveLength(2);
  harness.assertClean();
});

test("[WF-02] reject invalid media, recover with a valid upload, and cancel without exposing results", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "processing" });
  await upload(page, "corrupt.mp4");
  await expect(page.getByRole("heading", { name: "Analysis failed" })).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("UPLOAD_REJECTED_CORRUPT");
  const rejected = harness.latestAnalysisId!;
  expect([...harness.objectKeys].some(key => key.includes(rejected))).toBe(false);
  await page.getByRole("button", { name: "Start another analysis" }).click();
  await uploadAndReady(page);
  await queueAnalysis(page, ["ZoneA"]);
  const active = harness.latestAnalysisId!;
  await expect.poll(() => [...harness.sessions.values()].at(-1)?.status).toBe("processing");
  await page.getByRole("button", { name: "Cancel analysis" }).click();
  await expect(page.getByRole("heading", { name: "Analysis cancelled" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Zone measurements by interval" })).toHaveCount(0);
  expect(await request(page, "/analyses/" + active + "/results")).toBe(404);
  expect(await request(page, "/analyses/" + active + "/incident-reviews")).toBe(404);
  expect(harness.artifactRequestCount(active, "annotated.mp4")).toBe(0);
  expect(await request(page, "/analyses/" + active, "DELETE")).toBe(204);
  expect([...harness.objectKeys].some(key => key.includes(active))).toBe(false);
  harness.assertClean();
});

test("[CG-17/27] register and review camera zones, then block reuse on a changed view", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "processing" });
  const clearView = { sampled_frames: 5, flags: [], fingerprint: "0".repeat(64), width: 640, height: 360 };
  harness.cameraQuality = clearView;
  await uploadAndReady(page);
  await expect(page.getByRole("region", { name: "Camera quality" })).toContainText("No issues flagged · 5 sampled frames");
  await page.getByLabel("Camera ID for this recording").fill("lobby-east");
  await drawZones(page, ["Lobby"]);
  await page.getByRole("button", { name: "Edit Lobby" }).click();
  await page.getByLabel("Floor area (m²)").fill("25");
  await page.getByLabel("Area source").fill("Lobby floor plan");
  await page.getByText("Direction and occupancy planning").click();
  await page.getByLabel("Expected direction").selectOption("E");
  await page.getByLabel("Venue limit (people)").fill("10");
  await page.getByLabel("Limit source, owner and revision").fill("Venue handbook v2");
  await page.getByRole("button", { name: "Save zone" }).click();
  await page.getByRole("checkbox", { name: /Save this reviewed map/ }).check();
  await page.getByRole("button", { name: "Start analysis" }).click();
  await expect(page.getByRole("button", { name: "New video" })).toBeVisible();
  await expect.poll(() => [...harness.savedCameraConfigs.values()][0]).toMatchObject({
    camera_id: "lobby-east", camera_reference: { fingerprint: clearView.fingerprint, width: 640, height: 360 },
  });
  await page.getByRole("button", { name: "New video" }).click();
  await uploadAndReady(page, "tiny.mp4");
  await page.reload();
  await page.getByLabel("Registered camera").selectOption("lobby-east");
  await page.getByRole("button", { name: "Review saved zones" }).click();
  const review = page.getByRole("region", { name: "Review saved camera map" });
  await expect(review).toContainText("Lobby floor plan");
  await expect(review).toContainText("Venue handbook v2");
  await expect(page.locator(".zone-suggestion")).toHaveCount(1);
  const apply = page.getByRole("button", { name: "Use reviewed zones" });
  await expect(apply).toBeDisabled();
  await expect(page.getByRole("button", { name: "Start analysis" })).toBeDisabled();
  await review.getByRole("checkbox", { name: /camera view and zone boundaries/ }).check();
  await expect(apply).toBeDisabled();
  await review.getByRole("checkbox", { name: /checked the floor areas/ }).check();
  await apply.click();
  await expect(page.getByRole("list", { name: "Saved zones" })).toContainText("Limit 10 people");
  await page.getByRole("button", { name: "Start analysis" }).click();
  await expect(page.getByRole("button", { name: "New video" })).toBeVisible();
  await expect.poll(() => [...harness.savedCameraConfigs.values()].at(-1)).toMatchObject({
    camera_id: "lobby-east", zones: [{ zone_id: "Lobby", floor_area_m2: 25, capacity: 10 }],
  });
  await page.getByRole("button", { name: "New video" }).click();
  harness.cameraQuality = { ...clearView, fingerprint: "f".repeat(64) };
  await uploadAndReady(page);
  await page.getByLabel("Registered camera").selectOption("lobby-east");
  await expect(page.getByRole("region", { name: "Saved camera maps" })).toContainText("Possible camera view change");
  await expect(page.getByRole("button", { name: "Review saved zones" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Start analysis" })).toBeDisabled();
  harness.cameraQuality = { ...clearView, flags: ["dark", "blurred", "obstructed", "view_changed"] };
  await page.reload();
  const camera = page.getByRole("region", { name: "Camera quality" });
  await expect(camera).toContainText("Low light");
  await expect(camera).toContainText("Blur");
  await expect(camera).toContainText("Possible obstruction");
  await expect(camera).toContainText("Possible viewpoint change");
  harness.cameraQuality = undefined;
  await page.reload();
  await expect(camera).toContainText("Camera quality check unavailable");
  await page.getByLabel("Registered camera").selectOption("lobby-east");
  await expect(page.getByRole("button", { name: "Review saved zones" })).toHaveCount(0);
  await drawZones(page, ["Manual"]);
  await expect(page.getByRole("button", { name: "Start analysis" })).toBeEnabled();
});

type VoiceFixture = { spoken: string[]; cancellations: number; finish: () => void };
type FixtureWindow = Window & { crowdGuardVoice: VoiceFixture };

test("[CG-18] prioritize voice alerts, resume interrupted messages and clear speech on mute", async ({ page, crowdguard }) => {
  await page.addInitScript(() => {
    class FixtureUtterance {
      onend?: () => void;
      constructor(readonly text: string) {}
    }
    let active: FixtureUtterance | undefined;
    Object.defineProperty(window, "SpeechSynthesisUtterance", { value: FixtureUtterance });
    const fixture: VoiceFixture = {
      spoken: [],
      cancellations: 0,
      finish: () => {
        const utterance = active;
        active = undefined;
        utterance?.onend?.();
      },
    };
    (window as FixtureWindow).crowdGuardVoice = fixture;
    Object.defineProperty(window, "speechSynthesis", { value: Object.assign(new EventTarget(), {
      getVoices: () => [{ name: "Fixture voice", localService: true, lang: "en-US" }],
      speak: (utterance: FixtureUtterance) => {
        active = utterance;
        fixture.spoken.push(utterance.text);
      },
      cancel: () => {
        fixture.cancellations += 1;
        fixture.finish();
      },
    }) });
  });
  await crowdguard();
  const events: Array<{ sequence: number; end_s: number; zone_id: string; level: string }> = [];
  await page.route("**/api/v1/monitor", route => route.fulfill({
    json: { queued: 0, jobs: [{
      analysis_id: "an_voice", display_name: "Lobby.mp4", stage: "decode_detect_track", progress: 0.5, lease_active: true,
      snapshot: { run_id: "run-voice", policy: "fixture", frame_s: 2, window_end_s: 2,
        jpeg: "", zones: [], events: events.map(event => ({ ...event, emitted_at_ms: Date.now() })) },
    }] },
    headers: {
      "Access-Control-Allow-Origin": process.env.CROWDGUARD_E2E_APP_ORIGIN ?? "http://127.0.0.1:4183",
      "Access-Control-Allow-Headers": "X-Owner-ID",
    },
  }));
  await page.getByRole("link", { name: "Live", exact: true }).click();
  await page.getByRole("button", { name: "Enable alert sound" }).click();
  await page.getByRole("checkbox", { name: "Speak zone and level" }).check();
  const spoken = () => page.evaluate(() => (window as FixtureWindow).crowdGuardVoice.spoken);
  const finish = () => page.evaluate(() => (window as FixtureWindow).crowdGuardVoice.finish());
  events.push(
    { sequence: 1, end_s: 2, zone_id: "East", level: "MEDIUM" },
    { sequence: 2, end_s: 2, zone_id: "West", level: "MEDIUM" },
  );
  await expect.poll(spoken).toEqual(["Caution, zone West, feed 1"]);
  await expect(page.getByRole("heading", { name: "Feed 1 · Lobby.mp4" })).toBeVisible();
  events.push(
    { sequence: 3, end_s: 2, zone_id: "Stairs", level: "HIGH" },
    { sequence: 4, end_s: 2, zone_id: "North", level: "CRITICAL" },
  );
  await expect.poll(spoken).toEqual(["Caution, zone West, feed 1", "Critical, zone North, feed 1"]);
  await finish();
  await finish();
  await expect.poll(spoken).toEqual([
    "Caution, zone West, feed 1", "Critical, zone North, feed 1",
    "High, zone Stairs, feed 1", "Caution, zone West, feed 1",
  ]);
  await page.getByRole("button", { name: "Mute alerts" }).click();
  await finish();
  await expect.poll(spoken).toHaveLength(4);
  await expect.poll(() => page.evaluate(() => (window as FixtureWindow).crowdGuardVoice.cancellations)).toBe(2);
  await expect(page.getByRole("log", { name: "New zone alerts" })).toContainText("Caution · East");
});
