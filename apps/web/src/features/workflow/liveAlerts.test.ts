import { expect, it } from "vitest";
import type { LiveMonitor } from "../../api";
import { collectAlerts, describeEvent, type LiveEvent } from "./liveAlerts";

const event: LiveEvent = {
  sequence: 1, zone_id: "East gate", end_s: 2, level: "MEDIUM", previous_level: "LOW",
  people: 14, density: 2.4, capacity: 15, matched_signals: ["zone_density"], emitted_at_ms: 1000,
};
function monitor(events: LiveEvent[], run = "a"): LiveMonitor {
  return { queued: 0, jobs: [{
    display_name: "gate.mp4", analysis_id: "analysis", stage: "decode_detect_track", progress: 0.1,
    lease_active: true, snapshot: { run_id: run, frame_s: 5, window_end_s: 5, policy: "fixture",
      jpeg: "", zones: [], events },
  }] };
}

it("keeps the original measurement and orders simultaneous escalations by level", () => {
  const alerts = collectAlerts(monitor([event, { ...event, zone_id: "West", sequence: 2, level: "HIGH" }]), new Map(), 1350);
  expect(alerts.map(a => a.event.zone_id)).toEqual(["West", "East gate"]);
  expect(alerts[1].delayMs).toBe(350);
  expect(describeEvent(alerts[1].event)).toContain("Low → Caution · 2.40 people/m² · 14 tracked / limit 15");
});

it("ignores duplicates across reconnects while allowing a new attempt and new escalation", () => {
  const seen = new Map<string, number>();
  expect(collectAlerts(monitor([event]), seen, 1100)).toHaveLength(1);
  collectAlerts({ queued: 0, jobs: [] }, seen, 1150);
  expect(collectAlerts(monitor([event]), seen, 1200)).toHaveLength(0);
  expect(collectAlerts(monitor([event, { ...event, sequence: 2, level: "HIGH" }]), seen, 1300)).toHaveLength(1);
  expect(collectAlerts(monitor([event], "retry"), seen, 1400)).toHaveLength(1);
});

it("uses API time when the browser clock runs ahead", () => {
  const data = monitor([event]);
  data.jobs[0].snapshot!.server_time_ms = 1450;
  expect(collectAlerts(data, new Map(), 120000)[0].delayMs).toBe(450);
});

it("does not sound historical, low, unknown or unleased events", () => {
  expect(collectAlerts(monitor([event]), new Map(), 30000)).toEqual([]);
  const orphan = monitor([event]);
  orphan.jobs[0].lease_active = false;
  expect(collectAlerts(orphan, new Map(), 1150)).toEqual([]);
  expect(collectAlerts(monitor([{ ...event, level: "LOW" },
    { ...event, sequence: 2, level: "INSUFFICIENT_DATA" }]), new Map(), 1150)).toEqual([]);
});
