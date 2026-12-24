import { describe, expect, it } from "vitest";
import type { ZoneWindowResult } from "../../api";
import { riskIntervals, cautionEntries } from "./cautionAlerts";

function row(zone_id: string, start_s: number, level: ZoneWindowResult["assessment"]["level"]) {
  return { zone_id, window: { index: start_s, start_s, end_s: start_s + 1 }, assessment: { level } };
}

describe("Caution playback alerts", () => {
  const intervals = () => riskIntervals([
    row("west", 1, "MEDIUM"), row("east", 1, "MEDIUM"), row("west", 2, "MEDIUM"),
    row("west", 3, "HIGH"), row("west", 4, "MEDIUM"), row("east", 4, "INSUFFICIENT_DATA"),
  ]);

  it("merges consecutive windows in each zone without combining different zones or separate episodes", () => {
    expect(intervals()).toEqual([
      { zone: "west", start: 3, end: 4, level: "HIGH" },
      { zone: "east", start: 1, end: 2, level: "MEDIUM" },
      { zone: "west", start: 1, end: 3, level: "MEDIUM" },
      { zone: "west", start: 4, end: 5, level: "MEDIUM" },
    ]);
  });

  it("prioritizes critical intervals and never promotes unknown windows or sounds a Caution on High", () => {
    const highlights = riskIntervals([
      row("hall", 0, "LOW"), row("hall", 1, "HIGH"), row("hall", 2, "INSUFFICIENT_DATA"),
      row("hall", 3, "HIGH"), row("hall", 4, "CRITICAL"), row("hall", 5, "CRITICAL"),
    ]);
    expect(highlights).toEqual([
      { zone: "hall", start: 4, end: 6, level: "CRITICAL" },
      { zone: "hall", start: 1, end: 2, level: "HIGH" },
      { zone: "hall", start: 3, end: 4, level: "HIGH" },
    ]);
    expect(cautionEntries(highlights, 0, 5)).toEqual([]);
  });

  it("fires once at entry, supports simultaneous zones and detects intervals between playback ticks", () => {
    const alerts = intervals();
    expect(cautionEntries(alerts, 0.9, 1).map(a => a.zone)).toEqual(["east", "west"]);
    expect(cautionEntries(alerts, 1, 1.25)).toEqual([]);
    expect(cautionEntries(alerts, 3.9, 5.01).map(a => a.zone)).toEqual(["west"]);
  });

  it("only considers the destination window after a seek and excludes its exact end", () => {
    const alerts = intervals();
    expect(cautionEntries(alerts, null, 2).map(a => a.zone)).toEqual(["west"]);
    expect(cautionEntries(alerts, null, 3)).toEqual([]);
    expect(cautionEntries(alerts, null, 6)).toEqual([]);
  });
});
