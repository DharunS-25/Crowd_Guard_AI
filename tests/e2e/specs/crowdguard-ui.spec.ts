import type { Page } from "@playwright/test";

import { test, expect, upload, uploadAndReady, startAnalysis, queueAnalysis, setVideo } from "../support/fixtures";

async function blockAudio(page: Page) {
  await page.evaluate(() => {
    AudioContext.prototype.resume = async () => { throw new DOMException("Audio blocked", "NotAllowedError"); };
  });
}

test("[AX-01] silent live alerts are readable and announced once across repeated polls", async ({ page, crowdguard }) => {
  await crowdguard();
  await blockAudio(page);
  await page.setViewportSize({ width: 320, height: 720 });
  let polls = 0;
  let raised = false;
  await page.route("**/api/v1/monitor", route => {
    polls++;
    const zone = { zone_id: "Balcony", people: 18, density: 2.4, level: raised ? "MEDIUM" : "LOW" };
    return route.fulfill({ headers: { "Access-Control-Allow-Origin": "http://127.0.0.1:4183",
      "Access-Control-Allow-Headers": "X-Owner-ID" }, json: { queued: 0, jobs: [{
      analysis_id: "hall", display_name: "Hall.mp4", stage: "decode_detect_track", lease_active: true,
      progress: 0.4, snapshot: { run_id: "hall-run", frame_s: polls, window_end_s: polls, policy: "fixture",
        jpeg: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
        zones: [{ ...zone, reasons: [], capacity: 20, capacity_outlook: { state: "approaching", eta_s: polls } }],
        events: raised ? [{ ...zone, sequence: 1, end_s: 2, previous_level: "LOW" }] : [] },
    }] } });
  });
  await page.getByRole("link", { name: "Live", exact: true }).press("Enter");
  const feed = page.getByRole("article", { name: "Hall.mp4" });
  await expect(feed).toBeVisible();
  const sound = page.getByRole("button", { name: "Enable alert sound" });
  await sound.press("Space");
  await expect(sound).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByRole("alert")).toContainText("Audio unavailable");
  const log = page.getByRole("log", { name: "New zone alerts" });
  await log.evaluate(el => {
    document.body.dataset.announcements = "0";
    new MutationObserver(records => {
      for (const record of records) document.body.dataset.announcements =
        String(Number(document.body.dataset.announcements) + record.addedNodes.length);
    }).observe(el, { childList: true, subtree: true });
  });
  raised = true;
  await expect(log).toContainText("Hall.mp4 · Caution · Balcony · video 2.0 s");
  await expect(feed.locator(".live-events")).toContainText("Caution Balcony");
  const first = polls;
  await expect.poll(() => polls).toBeGreaterThan(first + 1);
  await expect(page.locator("body")).toHaveAttribute("data-announcements", "1");
  const readings = feed.getByRole("region", { name: "Zone readings for Hall.mp4" });
  await readings.press("ArrowRight");
  await expect(readings).toBeFocused();
  expect(await readings.evaluate(el => getComputedStyle(el).outlineStyle)).toBe("solid");
  expect(await page.locator(".live-page").evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("[AX-02] keyboard replay keeps text alerts and visible focus at 200% CSS zoom", async ({ page, crowdguard }) => {
  await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneC"]);
  await blockAudio(page);
  await page.setViewportSize({ width: 800, height: 900 });
  await page.evaluate(() => { document.documentElement.style.zoom = "2"; });
  const timeline = page.getByRole("region", { name: "Recording timeline" });
  await timeline.getByLabel("Timeline zone").press("Tab");
  await expect(timeline.getByLabel("Event type")).toBeFocused();
  await page.keyboard.press("Tab");
  const event = timeline.getByRole("button", { name: /ZoneC/ });
  await expect(event).toBeFocused();
  expect(await event.evaluate(el => getComputedStyle(el).outlineStyle)).toBe("solid");
  await event.press("Enter");
  await expect(event).toHaveAttribute("aria-current", "true");
  const alerts = page.getByRole("region", { name: "Caution alerts" });
  await alerts.getByRole("button", { name: "Enable alert sound" }).press("Enter");
  await expect(alerts).toContainText("Sound couldn’t start");
  await expect(alerts.locator(".playback-alert-state")).toContainText("Caution now ZoneC");
  const video = page.getByLabel("Annotated crowd analysis video");
  await video.press("Space");
  await expect(page.getByRole("status", { name: "New replay alerts" })).toContainText("Caution in ZoneC");
  for (const section of [timeline, alerts, page.locator(".video-shell")]) {
    expect(await section.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  }
});

test("[TL-01] filter simultaneous incidents and capacity events without losing a review draft", async ({ page, crowdguard }) => {
  await crowdguard({ capacityExample: true });
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA", "ZoneB", "ZoneC"]);
  const timeline = page.getByRole("region", { name: "Recording timeline" });
  const time = () => page.locator("#annotated-video").evaluate((video: HTMLVideoElement) => video.currentTime);
  await expect(timeline.getByRole("button")).toHaveCount(5);
  await expect(timeline.getByRole("button", { name: /0:01.0.*Risk escalation/ })).toHaveCount(2);
  const queue = page.locator(".incident-queue");
  await queue.locator("summary").click();
  const note = queue.getByLabel("Operator note");
  await note.fill("Check the entrance");
  const zone = timeline.getByLabel("Timeline zone");
  const type = timeline.getByLabel("Event type");
  await zone.selectOption("ZoneA");
  await expect.poll(time).toBeCloseTo(0.9, 1);
  await type.selectOption("warning");
  await expect.poll(time).toBeCloseTo(1.9, 1);
  await expect(timeline.getByRole("button")).toContainText("Experimental forecast · Reached");
  await zone.selectOption("ZoneB");
  await expect(timeline).toContainText("No events match");
  await type.selectOption("missed");
  await expect.poll(time).toBeCloseTo(2.9, 1);
  await expect(page.locator(".select-label select")).toHaveValue("ZoneB");
  await expect(note).toHaveValue("Check the entrance");
  await expect(queue).toContainText("2 pending");
});

test("[TL-04] a link renewal preserves the selected forecast and creates no risk incident", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ capacityExample: true, unknownRisk: true });
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA"]);
  const timeline = page.getByRole("region", { name: "Recording timeline" });
  const video = page.locator("#annotated-video");
  await timeline.getByRole("button", { name: /Capacity warning/ }).click();
  const time = () => video.evaluate((el: HTMLVideoElement) => el.currentTime);
  await expect.poll(time).toBeCloseTo(1.9, 1);
  await video.dispatchEvent("error");
  await expect.poll(() => harness.artifactRequestCount(harness.latestAnalysisId!, "annotated.mp4")).toBe(2);
  await expect(video).toHaveAttribute("src", /lease=2/);
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.readyState)).toBeGreaterThan(0);
  await expect.poll(time).toBeCloseTo(1.9, 1);
  await expect(page.locator(".incident-queue")).toHaveCount(0);
  await expect(timeline.getByRole("button")).toHaveCount(1);
});

test("[TL-02] a short warm-up clip has no fabricated events", async ({ page, crowdguard }) => {
  await crowdguard();
  await uploadAndReady(page, "short.mp4");
  await startAnalysis(page, ["ZoneA"]);
  const timeline = page.getByRole("region", { name: "Recording timeline" });
  await expect(timeline).toContainText("No recorded risk escalations");
  await expect(timeline.getByRole("button")).toHaveCount(0);
});

test("[TL-03] older results support keyboard replay after the first video link expires", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ firstArtifactExpires: "annotated.mp4" });
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA", "ZoneC"]);
  const timeline = page.getByRole("region", { name: "Recording timeline" });
  await expect.poll(() => harness.artifactRequestCount(harness.latestAnalysisId!, "annotated.mp4")).toBe(2);
  await expect(timeline.getByRole("button")).toHaveCount(2);
  await page.setViewportSize({ width: 375, height: 812 });
  await timeline.getByRole("button", { name: /ZoneC/ }).press("Enter");
  await expect(page.locator(".select-label select")).toHaveValue("ZoneC");
  await expect.poll(() => page.locator("#annotated-video").evaluate((video: HTMLVideoElement) => video.currentTime)).toBeCloseTo(0.9, 1);
  expect(await timeline.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("[WH-01] queue, missing capability and offline recovery never submit more work", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "queued" });
  await uploadAndReady(page);
  await queueAnalysis(page);
  await expect.poll(() => harness.auditRows.filter(row => row.event === "analysis.started").length).toBe(1);
  harness.options.updateAgeMs = 7 * 60_000;
  await page.getByRole("link", { name: "View processing details" }).click();
  const health = page.locator("#monitor .workflow-health");
  await expect(health).toContainText("Waiting in queue");
  await expect(health).toContainText("7 minutes");
  await expect(page.locator("#monitor")).not.toContainText("No recent progress");
  harness.options.worker = "validation-only";
  await expect(health).toContainText("Waiting for an analysis worker");
  harness.options.worker = "offline";
  await expect(health).toContainText("Worker offline");
  const writes: string[] = [];
  page.on("request", request => {
    if (request.url().includes("/api/v1/") && !["GET", "OPTIONS"].includes(request.method())) writes.push(request.method());
  });
  for (let i = 0; i < 3; i++) await health.getByRole("button", { name: "Refresh status" }).click();
  harness.options.worker = undefined;
  harness.options.updateAgeMs = 0;
  await expect(health).toContainText("Waiting in queue");
  harness.options.holdAt = undefined;
  await expect(page.locator("#monitor").getByRole("link", { name: "View results" })).toBeVisible();
  await expect(health).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(harness.auditRows.filter(row => row.event === "analysis.started")).toHaveLength(1);
});

test("[WH-02] validation readiness and fresh progress clear the stale warning", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "validating", worker: "analysis-only", updateAgeMs: 360_000 });
  await upload(page, "tiny.mp4");
  await page.getByRole("link", { name: "View processing details" }).click();
  const health = page.locator("#monitor .workflow-health");
  await expect(health).toContainText("Waiting for a validation worker");
  harness.options.worker = "validation-only";
  await expect(health).toContainText("no validation progress for 6 minutes");
  await expect(health).not.toContainText(/S3|storage|offline/);
  harness.options.updateAgeMs = 0;
  await expect(health).toContainText("Preparing video");
  await expect(page.locator("#monitor")).not.toContainText("No recent progress");
  harness.options.holdAt = undefined;
  await expect(health).toHaveCount(0);
  await expect(page.locator("#monitor .status-pill")).toHaveText("ready");
});

test("[WH-03] processing reconnect distinguishes both API failures from offline", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "processing" });
  await uploadAndReady(page);
  await queueAnalysis(page);
  await expect.poll(() => harness.statusObservations.some(row => row.status === "processing")).toBe(true);
  await page.evaluate(() => { location.hash = "monitor"; });
  const health = page.locator("#monitor .workflow-health");
  await expect(health).toContainText("Analysis running");
  await expect(page.locator("#monitor .workflow-progress-value")).toHaveText("64%");
  harness.options.updateAgeMs = 300_000;
  await expect(health).toContainText("No recent progress");
  harness.options.worker = "offline";
  await expect(health).toContainText("Worker offline");
  harness.options.analysisUnavailable = true;
  await expect(health).toContainText("Status connection interrupted");
  await expect(page.locator("#monitor")).not.toContainText(/Worker offline|No recent progress/);
  harness.options.worker = "unavailable";
  harness.options.analysisUnavailable = false;
  await expect(health).toContainText("Worker status unavailable");
  await expect(health).not.toContainText("Worker offline");
  harness.options.worker = undefined;
  harness.options.updateAgeMs = 0;
  await expect(health).toContainText("Analysis running");
  await expect(page.locator("#monitor")).not.toContainText(/interrupted|No recent progress/);
});

test("[WH-04] first status request fails, then reconnects on a narrow screen", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "validating" });
  await upload(page, "tiny.mp4");
  await expect.poll(() => harness.latestAnalysisId).toBeTruthy();
  await expect.poll(() => harness.statusObservations.some(row => row.status === "validating")).toBe(true);
  harness.options.analysisUnavailable = true;
  harness.options.worker = "offline";
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto("/?analysis=" + harness.latestAnalysisId + "#monitor");
  const monitor = page.locator("#monitor");
  await expect(monitor).toContainText("Status connection interrupted");
  await expect(monitor).not.toContainText(/No active video analysis|Worker offline/);
  harness.options.worker = undefined;
  harness.options.analysisUnavailable = false;
  await monitor.getByRole("button", { name: "Refresh status" }).click();
  await expect(monitor).toContainText("Preparing video");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("[ZQ-01] manual keyboard zone supports counts without measurements", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "queued" });
  await uploadAndReady(page);
  const canvas = page.getByRole("application", { name: "Zone drawing canvas" });
  await canvas.focus();
  for (const key of ["Enter", "ArrowRight", "Enter", "ArrowDown", "Space"]) await page.keyboard.press(key);
  await page.getByRole("button", { name: "Save zone" }).press("Enter");
  const summary = page.getByRole("region", { name: "Zone setup" });
  await expect(summary).toContainText("Counts available");
  for (const input of ["Area", "Limit", "Direction"]) await expect(summary).toContainText(input + " missing");
  await page.getByRole("button", { name: "Edit zone-1" }).focus();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Remove zone-1" })).toBeFocused();
  await page.getByRole("button", { name: /Start analysis/ }).press("Enter");
  await expect.poll(() => harness.auditRows.filter(row => row.event === "analysis.started").length).toBe(1);
});

test("[ZA-01] scene drafts are selective, editable and submitted as polygons", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await page.getByRole("button", { name: "Automatic layout" }).click();
  await page.getByRole("button", { name: "Preview suggestions" }).click();
  await expect(page.locator(".zone-suggestion")).toHaveCount(3);
  await page.getByRole("checkbox", {name: "auto-2"}).uncheck();
  await expect(page.locator(".zone-suggestion")).toHaveCount(2);
  await page.getByRole("button", {name: "Accept suggested zones"}).click();
  await page.getByRole("button", {name: "Edit auto-1"}).click();
  await page.getByLabel("Move corner").selectOption("0");
  const canvas = page.getByRole("application", {name: "Zone drawing canvas"});
  await canvas.press("ArrowRight");
  await canvas.press("Enter");
  await page.getByRole("button", {name: "Save zone"}).click();
  await page.getByRole("button", {name: "Start analysis"}).click();
  await expect.poll(() => [...harness.zoneConfigs.values()].flat().map(z => z.zone_id)).toEqual(["auto-1", "auto-3"]);
  expect([...harness.zoneConfigs.values()].flat()[0]).toMatchObject({
    points: [[expect.closeTo(.12),.2],[.36,.15],[.44,.4],[.28,.44],[.08,.36]],
  });
});

test("[ZA-02] no repeated detections offers manual drawing without an invented grid", async ({ page, crowdguard }) => {
  await crowdguard({ noCrowd:true });
  await uploadAndReady(page);
  await page.getByRole("button", {name:"Automatic layout"}).click();
  await expect(page.getByText(/Too few repeated person detections/)).toBeVisible();
  await expect(page.locator(".zone-suggestion")).toHaveCount(0);
  await page.getByRole("button", {name:"Draw manually"}).click();
  await expect(page.getByRole("button", {name:"Save zone"})).toBeVisible();
});

test("[ZQ-02] invalid sources cannot replace a saved zone or unlock outputs", async ({ page, crowdguard }) => {
  await crowdguard();
  await uploadAndReady(page);
  await page.getByRole("button", { name: "Automatic layout" }).click();
  await page.getByRole("button", { name: "Preview suggestions" }).click();
  await page.getByRole("button", { name: "Accept suggested zones" }).click();
  await page.getByRole("button", { name: "Edit auto-1" }).click();
  await page.getByLabel("Floor area (m²)").fill("18");
  const save = page.getByRole("button", { name: "Save zone" });
  await save.click();
  await expect(page.getByRole("alert")).toContainText("floor area source");
  await page.getByLabel("Area source").fill("Plan B revised");
  await page.getByText("Direction and occupancy planning", { exact: true }).click();
  await page.getByLabel("Venue limit (people)").fill("36");
  await save.click();
  await expect(page.getByRole("alert")).toContainText("venue limit source");
  await expect(page.getByRole("button", { name: /Start analysis/ })).toBeDisabled();
  await expect(page.getByRole("region", { name: "Zone setup" })).toContainText("0 of 3");
  await page.getByRole("button", { name: "Cancel edit" }).click();
  await expect(page.getByRole("button", { name: /Start analysis/ })).toBeEnabled();
});

test("[ZQ-03] measured zones from an automatic layout reach the analysis request", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await page.getByRole("button", { name: "Automatic layout" }).click();
  await page.getByRole("button", { name: "Preview suggestions" }).click();
  await page.getByRole("button", { name: "Accept suggested zones" }).click();
  await page.getByRole("button", { name: "Edit auto-1", exact: true }).click();
  await page.getByLabel("Floor area (m²)").fill("24");
  await page.getByLabel("Area source").fill("Fixture plan A3");
  await page.getByText("Direction and occupancy planning", { exact: true }).click();
  await page.getByLabel("Planning density (people/m²)").fill("1.5");
  await expect(page.getByText("Area estimate · 36 people")).toBeVisible();
  await page.getByLabel("Venue limit (people)").fill("30");
  await page.getByLabel("Limit source, owner and revision").fill("Fixture plan, manager, rev 1");
  await expect(page.getByText(/Above the entered venue limit/)).toBeVisible();
  await page.getByLabel("Expected direction").selectOption("W");
  await page.getByRole("button", { name: "Save zone" }).click();
  const summary = page.getByRole("region", { name: "Zone setup" });
  await expect(summary).toContainText("1 of 3");
  const first = summary.getByRole("listitem").first();
  for (const value of ["Area 24 m²", "Limit 30", "Direction Left"]) await expect(first).toContainText(value);
  await expect(summary.getByRole("listitem").last()).toContainText("Area missing");
  await page.getByRole("button", { name: /Start analysis/ }).click();
  await expect.poll(() => [...harness.zoneConfigs.values()].flat().find(z => z.zone_id === "auto-1"))
    .toMatchObject({ zone_id: "auto-1", floor_area_m2: 24, area_source: "Fixture plan A3", expected_direction: "W",
      capacity: 30, capacity_source: "Fixture plan, manager, rev 1" });
});

test("[UP-01] single upload reaches ready and loads a preview; awaiting_upload is visible during transfer", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ blockPart: 1 });
  await upload(page, "tiny.mp4");
  await harness.waitForBlockedPart();
  await expect(page.getByRole("button", { name: "Uploading…" })).toBeVisible();
  expect(harness.statusObservations.some((row) => row.status === "awaiting_upload")).toBe(true);

  harness.releasePart();
  await expect(page.getByRole("heading", { name: "Draw analysis zones" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Extracted video frame for zone mapping" })).toBeVisible();
  expect(harness.previewCalls).toBeGreaterThan(0);
  expect([...harness.sessions.values()][0].state).toBe("uploaded");
});

test("[UP-02] multipart upload verifies three ordered 5 MiB parts and respects the concurrency cap", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  const buffer = await uploadAndReady(page, "multi.mp4");
  const session = [...harness.sessions.values()][0];
  expect(session.part_count).toBe(3);
  expect([...session.parts.keys()].sort((a, b) => a - b)).toEqual([1, 2, 3]);
  expect([...session.parts.values()].reduce((total, part) => total + part.size_bytes, 0)).toBe(buffer.length);
  expect(harness.peakPuts).toBeLessThanOrEqual(3);
  expect([...harness.successfulPartPuts.entries()].sort()).toEqual([[1, 1], [2, 1], [3, 1]]);
});

test("[UP-03] a transient part 2 failure retries only part 2", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ failFirstPutPart: 2 });
  await uploadAndReady(page, "multi.mp4");
  expect(harness.putAttempts.get(1)).toBe(1);
  expect(harness.putAttempts.get(2)).toBe(2);
  expect(harness.putAttempts.get(3)).toBe(1);
  expect(harness.successfulPartPuts.get(2)).toBe(1);
});

test("[UP-04] an expired signed part URL is renewed for that part alone", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ expireFirstUrlPart: 2 });
  await uploadAndReady(page, "multi.mp4");
  const session = [...harness.sessions.values()][0];
  expect(session.signingCounts.get(1)).toBe(1);
  expect(session.signingCounts.get(2)).toBe(2);
  expect(session.signingCounts.get(3)).toBe(1);
  expect(harness.successfulPartPuts.size).toBe(3);
});

test("[UP-05] reload resumes from the server-verified parts and uploads only the unfinished part", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ blockPart: 3 });
  const videoBytes = await setVideo(page, "multi.mp4");
  await page.getByRole("button", { name: "Upload video", exact: true }).click();
  await harness.waitForBlockedPart();
  await expect.poll(() => [1, 2].filter((part) => harness.successfulPartPuts.get(part) === 1).length).toBe(2);

  const reload = page.reload();
  harness.interruptBlockedPart();
  await reload;
  await expect(page.getByRole("button", { name: "Resume upload", exact: true })).toBeVisible();
  await upload(page, "multi.mp4", "Resume upload", videoBytes);
  await expect(page.getByRole("heading", { name: "Draw analysis zones" })).toBeVisible();
  expect(harness.successfulPartPuts.get(1)).toBe(1);
  expect(harness.successfulPartPuts.get(2)).toBe(1);
  expect(harness.successfulPartPuts.get(3)).toBe(1);
});

test("[UP-17] pause preserves confirmed parts and resumes without another file selection", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ blockPart: 3 });
  await upload(page, "multi.mp4");
  await harness.waitForBlockedPart();
  await expect(page.locator(".upload-progress")).toContainText("2 of 3 parts confirmed");
  await expect(page.getByRole("progressbar", { name: "Video upload progress" })).toBeVisible();
  await page.getByRole("button", { name: "Pause upload" }).click();
  await expect(page.locator(".upload-card [role=status]")).toContainText("Upload paused");
  harness.interruptBlockedPart();
  expect(harness.activeMultipart.size).toBe(1);
  await page.getByRole("button", { name: "Resume upload" }).click();
  await expect(page.getByRole("heading", { name: "Draw analysis zones" })).toBeVisible();
  expect(harness.sessions.size).toBe(1);
  expect([...harness.putAttempts.entries()].sort()).toEqual([[1, 1], [2, 1], [3, 2]]);
  expect(harness.activeMultipart.size).toBe(0);
});

test("[UP-06] resume rejects a same-size altered file before sending any replacement part", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ failAllPutsPart: 3 });
  const original = await setVideo(page, "multi.mp4");
  await page.getByRole("button", { name: "Upload video", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Upload part 3 was rejected (HTTP 503)");
  expect(harness.successfulPartPuts.get(1)).toBe(1);
  expect(harness.successfulPartPuts.get(2)).toBe(1);
  const urlRequestsBeforeResume = harness.partUrlRequests.length;

  const altered = Buffer.from(original);
  altered[0] ^= 0xff;
  await setVideo(page, "multi.mp4", altered);
  await page.getByRole("button", { name: "Resume upload", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("selected file is different from the file already in this upload session");
  expect(harness.partUrlRequests).toHaveLength(urlRequestsBeforeResume);
  await page.getByRole("button", { name: "Cancel upload" }).click();
  await expect(page.locator(".upload-card [role=status]")).toContainText("Upload cancelled");
});

test("[UP-07] cancelling a multipart upload aborts storage and repeated delete stays idempotent", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ blockPart: 3 });
  await setVideo(page, "multi.mp4");
  await page.getByRole("button", { name: "Upload video", exact: true }).click();
  await harness.waitForBlockedPart();
  const session = [...harness.sessions.values()][0];
  await page.getByRole("button", { name: "Cancel upload" }).click();
  harness.interruptBlockedPart();
  await expect(page.locator(".upload-card [role=status]")).toContainText("Upload cancelled");
  expect(session.state).toBe("aborted");
  expect(session.parts.size).toBe(0);
  expect(harness.activeMultipart.size).toBe(0);
  const repeatedDeleteStatus = await page.evaluate(async (uploadId) => {
    const response = await fetch(`http://api.crowdguard.test/api/v1/uploads/${encodeURIComponent(uploadId)}`, {
      method: "DELETE",
      headers: { "X-Owner-ID": "owner-a" },
    });
    return response.status;
  }, session.upload_id);
  expect(repeatedDeleteStatus).toBe(204);
});

test("[PR-01] valid zones advance through the job lifecycle and show the current run", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page);
  const analysisId = harness.latestAnalysisId!;
  const observed = harness.statusObservations.filter((row) => row.analysis_id === analysisId).map((row) => row.status);
  for (const status of ["ready", "queued", "processing", "completed"]) expect(observed).toContain(status);
  await expect(page.locator(".run-summary .small-tag")).toContainText(`${analysisId}-run-1`);
});

test("[PR-05] an encoder failure shows a safe error and offers a new analysis", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ failAnalysis: true, failureCode: "ENCODE_FAILED" });
  await uploadAndReady(page);
  await queueAnalysis(page);
  await expect(page.getByRole("heading", { name: "Analysis failed" })).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("ENCODE_FAILED");
  await expect(page.getByRole("button", { name: "Start another analysis" })).toBeVisible();
  expect(harness.objectKeys.size).toBe(1);
});

test("[PR-07] queued processing can be cancelled without showing partial results", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "queued" });
  await uploadAndReady(page);
  await queueAnalysis(page);
  await expect(page.getByRole("heading", { name: "In queue" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel analysis" }).click();
  await expect(page.getByRole("heading", { name: "Analysis cancelled" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Zone measurements by interval" })).toHaveCount(0);
  expect(harness.auditRows.some((row) => row.event === "analysis.cancelled")).toBe(true);
});

test("[UP-10] a checksum rejection re-hashes and retries only the rejected part", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ checksumMismatchFirstPutPart: 2 });
  await upload(page, "multi.mp4");
  // The rejected 5 MiB slice must be hashed and sent twice before validation starts.
  await expect.poll(() => harness.successfulPartPuts.get(2), { timeout: 30_000 }).toBe(1);
  await expect(page.getByRole("heading", { name: "Draw analysis zones" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Extracted video frame for zone mapping" })).toBeVisible();
  expect(harness.putAttempts.get(1)).toBe(1);
  expect(harness.putAttempts.get(2)).toBe(2);
  expect(harness.putAttempts.get(3)).toBe(1);
  expect(harness.successfulPartPuts.get(2)).toBe(1);
  expect([...harness.sessions.values()][0].state).toBe("uploaded");
});

test("[UP-11] upload size and signed-part parameters are checked before storage writes", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  const tooLarge = await browserApi(page, "POST", "/uploads", {
    display_name: "large.mp4",
    size_bytes: 2 * 1024 * 1024 * 1024 + 1,
    content_type: "video/mp4",
    authorization_attested: true,
  });
  expect(tooLarge.status).toBe(413);
  expect(tooLarge.body).toMatchObject({ code: "UPLOAD_TOO_LARGE" });
  expect(harness.sessions.size).toBe(0);

  const created = await browserApi(page, "POST", "/uploads", {
    display_name: "two-parts.mp4",
    size_bytes: 5 * 1024 * 1024 + 1,
    content_type: "video/mp4",
    authorization_attested: true,
  });
  const uploadId = (created.body as { upload_id: string }).upload_id;
  const invalidPart = await browserApi(page, "POST", `/uploads/${uploadId}/part-urls`, {
    parts: [{ part_number: 3, size_bytes: 1, checksum_sha256: "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=" }],
  });
  expect(invalidPart.status).toBe(400);
  expect(invalidPart.body).toMatchObject({ code: "UPLOAD_PART_INVALID" });
  expect(harness.partUrlRequests).toHaveLength(0);
});

test("[UP-12] corrupt and text masquerading as video are rejected before zone setup", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  for (const [name, errorCode] of [["corrupt.mp4", "UPLOAD_REJECTED_CORRUPT"], ["text_as.mp4", "UPLOAD_REJECTED_FORMAT"]]) {
    if (name !== "corrupt.mp4") await page.getByRole("button", { name: "Start another analysis" }).click();
    await upload(page, name);
    await expect(page.getByRole("heading", { name: "Analysis failed" })).toBeVisible();
    await expect(page.getByRole("alert")).toContainText(errorCode);
    await expect(page.getByRole("heading", { name: "Draw analysis zones" })).toHaveCount(0);
    expect([...harness.objectKeys].some((key) => key.includes(harness.latestAnalysisId!))).toBe(false);
  }
});

test("[UP-13] a video over the duration limit is rejected before processing", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await upload(page, "long.mp4");
  await expect(page.getByRole("heading", { name: "Analysis failed" })).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("UPLOAD_REJECTED_DURATION");
  expect(harness.statusObservations.some((row) => row.status === "queued" || row.status === "processing")).toBe(false);
  expect(harness.objectKeys.has(`uploads/${harness.latestAnalysisId}/source`)).toBe(false);
});

test("[UP-16] an active-session quota returns a stable 429 without creating a third upload", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ maxUploadSessions: 2 });
  const request = () => browserApi(page, "POST", "/uploads", {
    display_name: "quota.mp4",
    size_bytes: 1024,
    content_type: "video/mp4",
    authorization_attested: true,
  });
  expect((await request()).status).toBe(201);
  expect((await request()).status).toBe(201);
  const limited = await request();
  expect(limited.status).toBe(429);
  expect(limited.body).toMatchObject({ code: "QUOTA_EXCEEDED" });
  expect(harness.sessions.size).toBe(2);
  expect(harness.uploadCalls.get("quota.mp4")).toBe(2);
});

test("[PR-02] starting before ready is rejected and a repeated start creates no second job", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  const pending = await browserApi(page, "POST", "/uploads", {
    display_name: "pending.mp4", size_bytes: 1024, content_type: "video/mp4", authorization_attested: true,
  });
  const pendingId = (pending.body as { analysis_id: string }).analysis_id;
  const early = await browserApi(page, "POST", `/analyses/${pendingId}/start`, { zone_config_id: "not-ready" });
  expect(early.status).toBe(409);
  expect(early.body).toMatchObject({ code: "INVALID_STATE" });

  await uploadAndReady(page);
  await startAnalysis(page);
  const session = [...harness.sessions.values()].at(-1)!;
  const repeated = await browserApi(page, "POST", `/analyses/${session.analysis_id}/start`, { zone_config_id: session.configId });
  expect(repeated.status).toBe(409);
  expect(harness.auditRows.filter((row) => row.event === "analysis.started" && row.analysis_id === session.analysis_id)).toHaveLength(1);
});

test("[PR-03] duplicate zone IDs are rejected without queuing an analysis", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  const response = await browserApi(page, "POST", "/zone-configs", {
    name: "Invalid duplicate zones",
    camera_id: "cam-1",
    zones: [
      { zone_id: "A", points: [[0.1, 0.1], [0.8, 0.1], [0.5, 0.8]] },
      { zone_id: "A", points: [[0.2, 0.2], [0.9, 0.2], [0.6, 0.9]] },
    ],
  });
  expect(response.status).toBe(422);
  expect(response.body).toMatchObject({ code: "ZONE_CONFIG_INVALID" });
  expect(harness.auditRows.some((row) => row.event === "analysis.started")).toBe(false);
  expect([...harness.sessions.values()][0].status).toBe("ready");
});

test("[PR-06] cancellation during processing leaves no partial results", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ holdAt: "processing" });
  await uploadAndReady(page);
  await queueAnalysis(page);
  await expect(page.getByRole("heading", { name: "Analyzing crowd flow" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel analysis" }).click();
  await expect(page.getByRole("heading", { name: "Analysis cancelled" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Zone measurements by interval" })).toHaveCount(0);
  expect(harness.auditRows.some((row) => row.event === "analysis.cancelled")).toBe(true);
});

test("[PR-08] a short clip shows warmup as insufficient data, never LOW", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page, "short.mp4");
  await startAnalysis(page);
  await expect(page.getByText(/INSUFFICIENT DATA ·/)).toBeVisible();
  await expect(page.locator(".risk-highlights")).toHaveCount(0);
  await expect(page.locator("tbody .risk-chip")).toHaveText(["Insufficient data"]);
  await expect(page.locator(".reason-codes").first()).toContainText("WARMUP_INCOMPLETE");
  expect((await page.locator(".risk-chip").allTextContents()).join(" ")).not.toContain("LOW");
  expect(harness.sessions.size).toBe(1);
});

test("[PR-09] an empty scene reports zero detections with an explicit quality warning", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page, "empty_scene.mp4");
  await startAnalysis(page);
  const analysisId = harness.latestAnalysisId!;
  const results = await browserApi(page, "GET", `/analyses/${analysisId}/results`);
  const windows = (results.body as { windows: Array<{ features: { values: { people_count_avg: number } }; data_quality: { warnings: string[] } }> }).windows;
  expect(windows.length).toBeGreaterThan(0);
  expect(windows.every((window) => window.features.values.people_count_avg === 0)).toBe(true);
  expect(windows.every((window) => window.data_quality.warnings.includes("NO_DETECTIONS"))).toBe(true);
  await expect(page.locator("tbody .risk-chip").first()).toHaveText("HIGH");
});

test("[DL-04] an artifact outside the published enum returns 404 without issuing a signed link", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page);
  const analysisId = harness.latestAnalysisId!;
  const before = harness.signedUrls.length;
  const response = await browserApi(page, "GET", `/analyses/${analysisId}/artifacts/%2E%2E%2Fsource.mp4`);
  expect(response.status).toBe(404);
  expect(harness.signedUrls).toHaveLength(before);
});

test("[IS-02] another owner cannot read, cancel, or download an analysis", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page);
  const session = [...harness.sessions.values()][0];
  const before = harness.signedUrls.length;
  const paths = [
    `/uploads/${session.upload_id}`,
    `/analyses/${session.analysis_id}`,
    `/analyses/${session.analysis_id}/results`,
    `/analyses/${session.analysis_id}/artifacts/results.json`,
  ];
  for (const path of paths) {
    const response = await browserApi(page, "GET", path, undefined, "owner-b");
    expect(response.status).toBe(404);
  }
  const cancel = await browserApi(page, "POST", `/analyses/${session.analysis_id}/cancel`, {}, "owner-b");
  expect(cancel.status).toBe(404);
  expect(harness.signedUrls).toHaveLength(before);
  expect(harness.auditRows.some((row) => row.event === "access.denied" && row.owner_id === "owner-b")).toBe(true);
});

test("[IS-03] unknown and malformed identifiers return safe 404 responses", async ({ page, crowdguard }) => {
  await crowdguard();
  for (const path of ["/uploads/unknown-id", "/analyses/unknown-id", "/analyses/%2E%2E%2Fsecret/results"]) {
    const response = await browserApi(page, "GET", path);
    expect([404, 422]).toContain(response.status);
    expect(JSON.stringify(response.body)).not.toMatch(/traceback|stack|c:\\\\|\/tmp\//i);
  }
});

test("[IS-05] upload, completion, analysis, artifact, cancel, and delete audit rows omit signed URLs", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page);
  const session = [...harness.sessions.values()][0];
  await browserApi(page, "GET", `/analyses/${session.analysis_id}/artifacts/results.json`);
  await browserApi(page, "POST", `/analyses/${session.analysis_id}/cancel`, {});
  await browserApi(page, "DELETE", `/analyses/${session.analysis_id}`);
  const events = harness.auditRows.map((row) => row.event);
  for (const event of ["upload.created", "upload.completed", "analysis.started", "artifact.link_issued", "analysis.cancelled", "analysis.deleted"]) {
    expect(events).toContain(event);
  }
  expect(harness.auditRows.every((row) => row.owner_id === "owner-a" && Boolean(row.analysis_id))).toBe(true);
  expect(JSON.stringify(harness.auditRows)).not.toMatch(/signedUrls|https?:\/\//i);
});

test("[CL-05] suite cleanup aborts any leftover multipart session and leaves no worker temp files", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ blockPart: 3 });
  await setVideo(page, "multi.mp4");
  await page.getByRole("button", { name: "Upload video", exact: true }).click();
  await harness.waitForBlockedPart();
  await harness.cleanupUnfinished(page);
  harness.assertClean();
  expect(harness.activeMultipart.size).toBe(0);
  expect(harness.activePuts).toBe(0);
});

async function browserApi(
  page: Page,
  method: "GET" | "POST" | "DELETE",
  path: string,
  body?: unknown,
  ownerId = "owner-a",
): Promise<{ status: number; body: unknown }> {
  return page.evaluate(async ({ apiOrigin, requestMethod, requestPath, requestBody, requestOwner }) => {
    const response = await fetch(`${apiOrigin}/api/v1${requestPath}`, {
      method: requestMethod,
      headers: { "X-Owner-ID": requestOwner, ...(requestBody === undefined ? {} : { "Content-Type": "application/json" }) },
      ...(requestBody === undefined ? {} : { body: JSON.stringify(requestBody) }),
    });
    let responseBody: unknown = null;
    if (response.status !== 204) {
      const text = await response.text();
      try { responseBody = JSON.parse(text); } catch { responseBody = text; }
    }
    return { status: response.status, body: responseBody };
  }, {
    apiOrigin: "http://api.crowdguard.test",
    requestMethod: method,
    requestPath: path,
    requestBody: body,
    requestOwner: ownerId,
  });
}

test("[MD-01, MD-05] fixture assessments keep severity separate from experimental anomaly evidence", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA", "ZoneB", "ZoneC"]);
  await expect(page.getByText("DEMONSTRATION", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("EXPERIMENTAL MODEL EVIDENCE")).toBeVisible();
  const zonePicker = page.locator(".select-label select");
  for (const [zone, level] of [["ZoneA", "HIGH"], ["ZoneB", "LOW"], ["ZoneC", "MEDIUM"]]) {
    await zonePicker.selectOption(zone);
    await expect(page.locator("tbody .risk-chip")).toHaveText([level, level, level]);
  }
  await page.locator("details.evidence-details summary").first().click();
  await expect(page.locator("details.evidence-details").first()).toContainText("fake-binary-anomaly");
  expect(harness.sessions.size).toBe(1);
});

test("[MD-08] unknown assessments are grey and never presented as LOW", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ unknownRisk: true });
  await uploadAndReady(page);
  await startAnalysis(page);
  await expect(page.getByText(/INSUFFICIENT DATA ·/)).toBeVisible();
  await expect(page.locator(".risk-chip")).toHaveText(["Insufficient data", "Insufficient data", "Insufficient data"]);
  expect((await page.locator(".risk-chip").allTextContents()).join(" ")).not.toContain("LOW");
  expect(harness.sessions.size).toBe(1);
});

test("[OV-10] risk highlights merge consecutive intervals, rank by level and seek the selected zone", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ incidentClipCount: 1 });
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneC", "ZoneB", "ZoneA"]);
  const video = page.locator("#annotated-video");
  await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.readyState)).toBeGreaterThan(0);
  await video.evaluate((element: HTMLVideoElement) => { element.currentTime = 1.2; });
  await expect(page.locator(".video-caption")).toContainText("1.2s");
  await page.getByText("Risk highlights (2) · Highest recorded level HIGH").click();
  expect(harness.artifactRequestCount(harness.latestAnalysisId!, "incident_clips.zip")).toBe(0);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download 1 incident clip (ZIP)" }).click();
  expect((await download).suggestedFilename()).toContain("incident_clips.zip");
  expect(harness.artifactRequestCount(harness.latestAnalysisId!, "incident_clips.zip")).toBe(1);
  const highlights = page.getByRole("list", { name: "Risk intervals, highest level first" }).getByRole("button");
  await expect(highlights).toHaveCount(2);
  await expect(highlights.first()).toContainText("ZoneA");
  await expect(highlights.first()).toContainText("0:00.0–0:03.0");
  await expect(highlights.last()).toContainText("ZoneC");
  await highlights.first().click();
  await expect(page.locator(".select-label select")).toHaveValue("ZoneA");
  await expect(highlights.first()).toHaveAttribute("aria-current", "true");
  await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.currentTime)).toBeLessThan(0.1);
});

test("[OV-05, OV-06] the annotated H.264 video plays and playback time selects the matching window", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page);
  const video = page.locator("#annotated-video");
  await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.readyState >= 1 ? element.duration : 0)).toBeGreaterThan(2.9);
  await video.evaluate((element: HTMLVideoElement) => { element.currentTime = 1.2; });
  await expect(page.locator("tbody tr.active-row")).toContainText("HIGH");
  await expect(page.locator(".video-caption")).toContainText("1.2s");
  expect(harness.artifactRequestCount(harness.latestAnalysisId!, "annotated.mp4")).toBeGreaterThan(0);
});

test("processed videos reopen for playback and play one alarm for a continuous Caution interval", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneC"]);
  await page.getByRole("link", { name: "Videos", exact: true }).click();
  await page.getByRole("link", { name: "Watch video" }).click();
  await expect(page.getByRole("heading", { name: "Caution alerts" })).toBeVisible();
  const video = page.locator("#annotated-video");
  await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.readyState)).toBeGreaterThan(0);
  await expect(page.locator(".playback-alert-state")).toContainText("ZoneC");
  await page.evaluate(() => {
    const original = AudioContext.prototype.createOscillator;
    document.body.dataset.toneStarts = "0";
    AudioContext.prototype.createOscillator = function () {
      const node = original.call(this);
      const start = node.start.bind(node);
      node.start = (time?: number) => {
        document.body.dataset.toneStarts = String(Number(document.body.dataset.toneStarts) + 1);
        start(time);
      };
      return node;
    };
  });
  await page.getByRole("button", { name: "Enable alert sound" }).click();
  await expect(page.getByRole("button", { name: "Mute alert sound" })).toHaveAttribute("aria-pressed", "true");
  await video.evaluate(async (element: HTMLVideoElement) => { await element.play(); });
  await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.currentTime)).toBeGreaterThan(1.2);
  await expect(page.locator("body")).toHaveAttribute("data-tone-starts", "2");
  await page.getByRole("button", { name: "Mute alert sound" }).click();
  await expect(page.getByRole("button", { name: "Enable alert sound" })).toHaveAttribute("aria-pressed", "false");
  await video.evaluate((element: HTMLVideoElement) => { element.pause(); element.currentTime = 0; });
  await page.getByText("Alarm sound", { exact: true }).click();
  const pcmLength = 3200;
  const wave = Buffer.alloc(44 + pcmLength);
  wave.write("RIFF", 0);
  wave.writeUInt32LE(wave.length - 8, 4);
  wave.write("WAVEfmt ", 8);
  wave.writeUInt32LE(16, 16);
  wave.writeUInt16LE(1, 20);
  wave.writeUInt16LE(1, 22);
  wave.writeUInt32LE(8000, 24);
  wave.writeUInt32LE(16000, 28);
  wave.writeUInt16LE(2, 32);
  wave.writeUInt16LE(16, 34);
  wave.write("data", 36);
  wave.writeUInt32LE(pcmLength, 40);
  for (let index = 0; index < pcmLength / 2; index++) {
    wave.writeInt16LE(Math.round(2400 * Math.sin(2 * Math.PI * 440 * index / 8000)), 44 + index * 2);
  }
  await page.getByLabel("Choose a local audio file").setInputFiles({ name: "custom-alarm.wav", mimeType: "audio/wav", buffer: wave });
  await expect(page.getByText("Selected: custom-alarm.wav")).toBeVisible();
  await page.evaluate(() => {
    const original = AudioContext.prototype.createBufferSource;
    document.body.dataset.clipStarts = "0";
    AudioContext.prototype.createBufferSource = function () {
      const node = original.call(this);
      const start = node.start.bind(node);
      node.start = (...args: Parameters<AudioBufferSourceNode["start"]>) => {
        document.body.dataset.clipStarts = String(Number(document.body.dataset.clipStarts) + 1);
        start(...args);
      };
      return node;
    };
  });
  await page.getByRole("button", { name: "Enable alert sound" }).click();
  await expect(page.getByRole("button", { name: "Mute alert sound" })).toBeVisible();
  await video.evaluate(async (element: HTMLVideoElement) => { await element.play(); });
  await expect(page.locator("body")).toHaveAttribute("data-clip-starts", "1");
  await expect(page.locator("body")).toHaveAttribute("data-tone-starts", "2");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("link", { name: "Back to videos" })).toBeVisible();
});

test("[BR-02] questions link to measurements without claiming unsupported safety outcomes", async ({ page, crowdguard }) => {
  await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA", "ZoneB"]);
  await page.setViewportSize({ width: 390, height: 844 });
  const form = page.getByRole("form", { name: "Ask this video" });
  const input = form.getByLabel("Ask this video", { exact: true });
  await input.fill("Which zone reached High first?");
  await input.press("Enter");
  await expect(form.getByRole("status")).toContainText("HIGH interval · ZoneA");
  await input.fill('Count in "ZoneB" at 0:01');
  await form.getByRole("button", { name: "Find" }).click();
  await expect(form.getByRole("status")).toContainText("6 tracked");
  await form.getByRole("button", { name: /Review 0:01/ }).click();
  await expect(page.locator(".select-label select")).toHaveValue("ZoneB");
  await expect(page.locator(".video-caption")).toContainText("1.0s");
  await input.fill("Is this venue safe?");
  await input.press("Enter");
  await expect(form.getByRole("status")).toContainText("recorded measurements only");
  await expect(form.getByRole("button", { name: /Review/ })).toHaveCount(0);
  expect(await form.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("[BR-01] older runs show a seekable count increase and a private local review brief", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page);
  const brief = page.getByRole("region", { name: "Automatic video review" });
  await expect(brief).toContainText("5 to 6 people");
  await expect(brief).not.toContainText("Experimental count forecast");
  await brief.getByRole("button", { name: /Largest count increase/ }).click();
  await expect(page.locator(".video-caption")).toContainText("1.0s");
  const next = page.waitForEvent("download");
  await brief.getByRole("button", { name: "Download brief" }).click();
  const file = await next;
  expect(file.suggestedFilename()).toEqual("crowdguard-review.txt");
  const { readFile } = await import("node:fs/promises");
  const text = await readFile(await file.path(), "utf8");
  expect(text).toContain("DEMONSTRATION");
  expect(text).toContain("ZoneA · +1 · 5 to 6");
  expect(text).not.toContain("https://");
  expect(harness.sessions.size).toBe(1);
});

test("[IR-01] review an older recording, replay a zone, persist notes and export the handoff", async ({ page, crowdguard }) => {
  await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneC", "ZoneB", "ZoneA"]);
  const queue = page.locator(".incident-queue");
  await queue.locator("summary").click();
  await expect(queue).toContainText("2 pending");
  await expect(queue).toContainText("ZoneA · HIGH at");
  await queue.getByRole("button", { name: "Replay incident" }).click();
  await expect.poll(() => page.locator("#annotated-video").evaluate((video: HTMLVideoElement) => video.currentTime)).toBeGreaterThan(0);
  await expect(page.locator(".select-label select")).toHaveValue("ZoneA");
  await queue.getByLabel("Review status").selectOption("reviewed");
  await queue.getByLabel("Operator note").fill("Checked the entrance");
  await expect(queue.getByText("Download handoff")).toBeDisabled();
  await queue.getByText("Save review").click();
  await expect(queue).toContainText("1 pending");
  await queue.getByText("Next pending").click();
  await expect(queue).toContainText("ZoneC · MEDIUM at");
  await queue.getByLabel("Review status").selectOption("follow_up");
  await queue.getByLabel("Operator note").fill("Verify headcount");
  await queue.getByText("Save review").click();
  await expect(queue).toContainText("Review saved");
  await page.reload();
  await queue.locator("summary").click();
  await expect(queue.getByLabel("Operator note")).toHaveValue("Verify headcount");
  await expect(queue.getByLabel("Review status")).toHaveValue("follow_up");
  const next = page.waitForEvent("download");
  await queue.getByText("Download handoff").click();
  const report = await next;
  expect(report.suggestedFilename()).toBe("crowdguard-handoff.txt");
  const { readFile } = await import("node:fs/promises");
  const text = await readFile(await report.path(), "utf8");
  expect(text).toContain("DEMONSTRATION");
  expect(text).toContain("[Follow-up] ZoneC");
  expect(text).toContain("[Reviewed] ZoneA");
  expect(text).toContain("Verify headcount");
  expect(text).toContain("Checked the entrance");
  expect(text.indexOf("Verify headcount")).toBeLessThan(text.indexOf("Checked the entrance"));
  expect(text).not.toContain("https://");
  await page.setViewportSize({ width: 375, height: 810 });
  expect(await queue.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("[IR-02] stale reviews keep the draft until the operator explicitly reloads", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA"]);
  const queue = page.locator(".incident-queue");
  await queue.locator("summary").click();
  await queue.getByLabel("Operator note").fill("My draft");
  const path = `/analyses/${harness.latestAnalysisId}/incident-reviews`;
  await page.evaluate(async path => {
    const url = "http://api.crowdguard.test/api/v1" + path;
    const [{ run_id, zone_id, window_index, revision }] = await (await fetch(url)).json();
    await fetch(url, { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ run_id, zone_id, window_index, revision, note: "Saved elsewhere", status: "reviewed" }) });
  }, path);
  await queue.getByText("Save review").click();
  await expect(queue.getByRole("alert")).toContainText("Another edit");
  await expect(queue.getByLabel("Operator note")).toHaveValue("My draft");
  await expect(queue.getByText("Save review")).toBeDisabled();
  await queue.getByText("Discard draft and reload").click();
  await expect(queue.getByLabel("Operator note")).toHaveValue("Saved elsewhere");
  await queue.getByLabel("Review status").selectOption("open");
  await queue.getByText("Save review").click();
  await expect(queue).toContainText("1 pending");
});

test("[DL-01] all six analysis artifacts download from fresh links", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page);
  await expect(page.locator(".incident-download")).toHaveCount(0);
  await page.getByText("Downloads and analysis details", { exact: true }).click();
  for (const [label, artifact] of [
    ["Results JSON", "results.json"],
    ["Features CSV", "features.csv"],
    ["Zone risk CSV", "zone_risk.csv"],
    ["Overlay manifest", "overlay_manifest.json"],
    ["Annotated MP4", "annotated.mp4"],
    ["Checksums manifest", "manifest.json"],
  ]) {
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: label }).click();
    expect((await download).suggestedFilename()).toContain(artifact);
  }
  expect(harness.auditRows.filter((row) => row.event === "artifact.link_issued")).toHaveLength(7);
});

test("[DL-03] an expired artifact link fails and a new request provides a working link", async ({ page, crowdguard }) => {
  const harness = await crowdguard({ firstArtifactExpires: "results.json" });
  await uploadAndReady(page);
  await startAnalysis(page);
  const analysisId = harness.latestAnalysisId!;
  const firstLink = await page.evaluate(async (id) => {
    const response = await fetch(`http://api.crowdguard.test/api/v1/analyses/${encodeURIComponent(id)}/artifacts/results.json`, {
      headers: { "X-Owner-ID": "owner-a" },
    });
    return response.json() as Promise<{ url: string }>;
  }, analysisId);
  const firstStatus = await page.evaluate(async (url) => (await fetch(url)).status, firstLink.url);
  expect(firstStatus).toBe(403);

  await page.getByText("Downloads and analysis details", { exact: true }).click();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Results JSON" }).click();
  expect((await download).suggestedFilename()).toContain("results.json");
  expect(harness.artifactRequestCount(analysisId, "results.json")).toBe(2);
});

test("[UP-14] private storage details and signed URLs stay out of browser storage and console logs", async ({ page, crowdguard }) => {
  const consoleMessages: string[] = [];
  page.on("console", (message) => consoleMessages.push(message.text()));
  const harness = await crowdguard();
  await uploadAndReady(page);
  const browserState = await page.evaluate(() => ({
    text: document.body.innerText,
    storage: [sessionStorage, localStorage].flatMap((store) => Object.keys(store).map((key) => `${key}:${store.getItem(key)}`)),
  }));
  const persistentValues = [...browserState.storage, browserState.text, ...consoleMessages];
  for (const signedUrl of harness.signedUrls) {
    expect(persistentValues.some((value) => value.includes(signedUrl))).toBe(false);
  }
  for (const objectKey of harness.objectKeys) {
    expect(persistentValues.some((value) => value.includes(objectKey))).toBe(false);
  }
  expect(persistentValues.join("\n")).not.toMatch(/s3\.crowdguard\.test|X-Amz-Credential|AKIA[0-9A-Z]{16}/i);
  expect(JSON.stringify(harness.auditRows)).not.toContain("url");
});

test("[IS-01] same filenames receive distinct analysis and run IDs with only the newest result visible", async ({ page, crowdguard }) => {
  const harness = await crowdguard();
  await uploadAndReady(page, "tiny.mp4");
  await startAnalysis(page);
  const firstAnalysisId = harness.latestAnalysisId!;
  const firstRunId = `${firstAnalysisId}-run-1`;

  await page.getByRole("button", { name: "New video", exact: true }).click();
  await uploadAndReady(page, "tiny.mp4");
  await startAnalysis(page);
  const secondAnalysisId = harness.latestAnalysisId!;
  const secondRunId = `${secondAnalysisId}-run-1`;
  expect(secondAnalysisId).not.toBe(firstAnalysisId);
  expect(secondRunId).not.toBe(firstRunId);
  await expect(page.locator(".results-card")).toContainText(secondRunId);
  await expect(page.locator(".results-card")).not.toContainText(firstRunId);
  expect(harness.sessions.size).toBe(2);
});

test("[IS-04] a hostile display filename is rendered as text, not active markup", async ({ page, crowdguard }) => {
  await crowdguard();
  const hostileName = "<img src=x onerror=alert(1)>.mp4";
  await uploadAndReady(page, hostileName, Buffer.from("not-a-real-video"));
  await expect(page.locator(".source-name")).toContainText(hostileName);
  await expect(page.locator(".source-name img, .source-name script")).toHaveCount(0);
  await expect(page.locator(".drop-zone img[onerror], .drop-zone script")).toHaveCount(0);
});

test("[CP-02] capacity warning links to its recorded zone and compares subsequent counts", async ({ page, crowdguard }) => {
  await crowdguard({ capacityExample: true });
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA", "ZoneB"]);
  const warnings = page.locator(".capacity-history");
  await warnings.locator("summary").click();
  await expect(warnings).toContainText("Reached · 3.0 s horizon");
  const missed = warnings.getByRole("button", { name: /ZoneB/ });
  await expect(missed).toContainText("No advance warning");
  await expect(missed).toContainText("Warm-up was still in progress");
  await missed.click();
  await expect(page.locator(".select-label select")).toHaveValue("ZoneB");
  await expect.poll(() => page.locator("#annotated-video").evaluate((el: HTMLVideoElement) => el.currentTime)).toBeCloseTo(2.9, 1);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download brief" }).click();
  const { readFile } = await import("node:fs/promises");
  const brief = await readFile(await (await download).path(), "utf8");
  expect(brief).toContain("ZoneB · 0:03.0 · At or above limit · No advance warning · Warm-up was still in progress");
  expect(brief).toContain("ZoneA · 0:02.0");
  expect(brief).toContain("The warning came 1.0 s before the crossing.");
  expect(brief).not.toContain("https://");
  await warnings.getByRole("button", { name: /ZoneA/ }).click();
  await expect(page.locator(".current-zones")).toContainText("Limit projected in ~1.0 s");
  await expect(page.locator(".current-zones")).toContainText("HIGH");
  await page.setViewportSize({ width: 375, height: 812 });
  expect(await warnings.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("[CP-03] legacy recordings still play without invented explanations", async ({ page, crowdguard }) => {
  await crowdguard();
  await uploadAndReady(page);
  await startAnalysis(page, ["ZoneA"]);
  await expect(page.getByRole("button", { name: "Download brief" })).toBeVisible();
  await expect(page.locator(".capacity-history")).toHaveCount(0);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download brief" }).click();
  const { readFile } = await import("node:fs/promises");
  expect(await readFile(await (await download).path(), "utf8")).not.toContain("Experimental capacity review");
});

test("[CP-01] parallel monitor separates runs and sounds once on escalation", async ({ page, crowdguard }) => {
  await crowdguard();
  let raised = false;
  let emitted = 0;
  let polls = 0;
  let ended = false;
  await page.route("**/api/v1/monitor", route => {
    polls++;
    const jobs = ["East", "West"].map((zone_id, index) => {
      const level = raised && !index ? "MEDIUM" : "LOW";
      return {
        analysis_id: "an_" + zone_id, display_name: zone_id + ".mp4", stage: "decode_detect_track",
        progress: 0.3, lease_active: true,
        snapshot: {
          run_id: "run-" + index, policy: "fixture", frame_s: polls, window_end_s: polls,
          jpeg: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
          zones: [{ zone_id, level, people: 12, capacity: index ? 15 : 10, density: level === "LOW" ? 1 : 2, reasons: [],
            capacity_outlook: index ? { version: "capacity.v1", state: "approaching", eta_s: 1.5,
              rising_pairs: 6, rate_per_s: 2, horizon_s: 3 } : { version: "capacity.v1", state: "at_limit" } }],
          events: level === "LOW" ? [] : [{ sequence: 1, end_s: 2, zone_id, level,
            emitted_at_ms: emitted, previous_level: "LOW", people: 11, capacity: 10,
            density: 2.35, matched_signals: ["zone_density"] }],
        },
      };
    });
    return route.fulfill({ json: { queued: 0, jobs: ended ? [] : jobs },
      headers: { "Access-Control-Allow-Origin": "http://127.0.0.1:4183", "Access-Control-Allow-Headers": "X-Owner-ID" } });
  });
  await page.getByRole("link", {name:"Live", exact:true}).click();
  await expect(page.locator(".live-feed")).toHaveCount(2);
  await expect(page.locator(".live-feed").first()).toContainText("2 over");
  await expect(page.locator(".live-feed").last()).toContainText("West · Approaching capacity");
  await expect(page.locator(".live-feed").last()).toContainText("~1.5 s · 6/6 rising comparisons");
  await expect(page.locator(".live-feed").first()).not.toContainText("Approaching capacity");
  await page.evaluate(() => {
    const original = AudioContext.prototype.createOscillator;
    document.body.dataset.toneStarts = "0";
    AudioContext.prototype.createOscillator = function () {
      const node = original.call(this);
      const start = node.start.bind(node);
      node.start = (time?: number) => {
        document.body.dataset.firstTone ??= String(Date.now());
        document.body.dataset.toneStarts = String(Number(document.body.dataset.toneStarts) + 1);
        start(time);
      };
      return node;
    };
  });
  await page.getByRole("button", { name: "Enable alert sound" }).click();

  await expect(page.getByRole("button", { name: "Mute alerts" })).toBeVisible();
  emitted = Date.now();
  raised = true;
  const notice = page.locator(".live-notice");
  await expect(notice).toContainText("Caution · East · video 2.0 s");
  await expect(notice).toContainText("East.mp4 · Low → Caution · 2.35 people/m² · 11 tracked / limit 10");
  await expect(page.locator(".live-feed").first()).toContainText("Caution");
  await expect(page.locator(".live-feed").last()).toContainText("Low");
  await expect(page.locator("body")).toHaveAttribute("data-tone-starts", "2");
  const latency = Number(await page.locator("body").getAttribute("data-first-tone")) - emitted;
  console.log("Simulated assessment to first scheduled tone (ms)", latency);
  expect(latency).toBeGreaterThanOrEqual(0);
  expect(latency).toBeLessThan(2000);
  const previous = polls;
  await expect.poll(() => polls).toBeGreaterThan(previous);
  await expect(page.locator("body")).toHaveAttribute("data-tone-starts", "2");
  await page.getByRole("link", { name: "Videos", exact: true }).click();
  await expect(page.getByRole("button", { name: "Mute alerts" })).toBeVisible();
  await expect(notice).toContainText("East.mp4");
  await page.getByRole("link", { name: "Live", exact: true }).click();
  ended = true;
  await expect(page.getByText("No videos processing")).toBeVisible();
  await expect(page.locator(".live-feed")).toHaveCount(0);
});

test("dashboard exposes the main workflow and video picker on a narrow screen with the keyboard", async ({ page, crowdguard }) => {
  await crowdguard();
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/");
  const navigation = page.getByRole("navigation", { name: "Primary navigation" });
  await expect(navigation.getByRole("link")).toHaveText(["Analyze", "Videos", "Live"]);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Choose a video", { exact: true })).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
  await navigation.getByRole("link", { name: "Videos" }).click();
  await page.getByRole("combobox", { name: "Show", exact: true }).selectOption("ready");
  await expect(page).toHaveURL(/#ready-videos$/);
  await expect(page.getByRole("heading", { name: "Videos", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Upload a video", exact: true })).toHaveCount(0);
  await navigation.getByRole("link", { name: "Analyze" }).click();
  await uploadAndReady(page);
  await navigation.getByRole("link", { name: "Videos" }).click();
  await page.getByRole("combobox", { name: "Show", exact: true }).selectOption("ready");
  await page.getByRole("button", { name: "Set zones", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Draw analysis zones" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Upload a video", exact: true })).toHaveCount(0);
});
