import { describe, expect, it } from "vitest";

import { occupancySummary, sortWindows, windowAtTime } from "./windowSync";
import { countReview } from "./countReview";
import { askVideo } from "./askVideo";

it("compares the final observed count only against a configured limit", () => {
  const row = windowRow("Hall", 0, 0, 1);
  expect(occupancySummary(row)).toBeNull();
  for (const [count, label] of [[0, "10 below"], [10, "At limit"], [13, "3 above"]] as const) {
    row.features.values = { configured_capacity: 10, people_count_end: count, people_count_avg: 3 };
    expect(occupancySummary(row)).toContain(label);
  }
});
import type { ZoneWindowResult } from "../../api";
import { capacityReview, outlookText } from "./capacity";
import { recordingTimeline } from "./timeline";

describe("recording timeline", () => {
  it("orders simultaneous zone escalations, skips repeats and includes a renewed rise", () => {
    const rows = ["HIGH", "HIGH", "MEDIUM", "HIGH"].map((level, index) => {
      const row = windowRow("B", index, index, index + 1);
      row.assessment.level = level as "HIGH" | "MEDIUM";
      return row;
    });
    const simultaneous = { ...rows[0], zone_id: "A" };
    const events = recordingTimeline([...rows, simultaneous].reverse(), []);
    expect(events.map(e => [e.row.zone_id, e.time, e.kind])).toEqual([
      ["A", 1, "risk"], ["B", 1, "risk"], ["B", 4, "risk"],
    ]);
    expect(new Set(events.map(e => e.id)).size).toBe(3);
    expect(recordingTimeline([{ ...rows[0], camera_id: "other" }, rows[0]], [])).toHaveLength(2);
  });

  it("keeps an unconfirmed projection out of the incident list", () => {
    const row = windowRow("Exit", 0, 0, 1);
    row.assessment.level = "LOW";
    row.features.values = { configured_capacity: 10, people_count_end: 8 };
    row.data_quality = { state: "OK", frames_expected: 10, frames_decoded: 10 };
    row.capacity_outlook = { state: "approaching", eta_s: 1, horizon_s: 3 };
    const events = recordingTimeline([row], capacityReview([row]));
    expect(events.map(e => [e.kind, e.outcome])).toEqual([["warning", "Incomplete"]]);
    expect(row.assessment.level).toBe("LOW");
    expect(recordingTimeline([windowRow("Exit", 0, 0, .8)], [])).toEqual([]);
  });
});

it("checks projections only against later usable counts in the same zone and run", () => {
  const rows = [0, 1, 2, 3].map(index => {
    const row = windowRow("East", index, index, index + 1);
    row.features.values = { configured_capacity: 8, people_count_end: 6 };
    row.data_quality = { state: "OK", frames_expected: 10, frames_decoded: 10 };
    row.capacity_outlook = { state: "no_projection" };
    return row;
  });
  rows[0].capacity_outlook = { state: "approaching", eta_s: 2, horizon_s: 3, rising_pairs: 5 };
  expect(outlookText(rows[0].capacity_outlook)).toContain("5/6");
  expect(capacityReview(rows)[0].outcome).toBe("Not reached");
  expect(capacityReview(rows.slice(0, 3))[0].outcome).toBe("Incomplete");
  rows[2].capacity_outlook = { state: "at_limit" };
  rows[2].features.values.people_count_end = 8;
  expect(capacityReview(rows)).toHaveLength(1);
  expect(capacityReview([...rows].reverse())[0].outcome).toBe("Reached");
  for (const key of ["analysis_id", "run_id", "camera_id", "zone_id"] as const) {
    const isolated = rows.map((row, index) => index === 2 ? { ...row, [key]: "other" } : row);
    expect(capacityReview(isolated)[0].outcome).toBe("Incomplete");
  }
  rows[1].capacity_outlook = { state: "unreliable" };
  expect(capacityReview(rows)[0].outcome).toBe("Incomplete");
  expect(capacityReview(rows)).toHaveLength(1);
  rows[1].capacity_outlook = { state: "warming_up" };
  expect(capacityReview(rows.slice(1))[0].outcome).toBe("No advance warning");
  expect(capacityReview(rows.slice(2))).toEqual([]);
  expect(capacityReview([windowRow("Old", 0, 0, 1)])).toEqual([]);
});

function capacityRows(counts: number[], zone = "Gate"): ZoneWindowResult[] {
  return counts.map((count, index) => ({
    ...windowRow(zone, index, index, index + 1),
    data_quality: { state: "OK", frames_expected: 10, frames_decoded: 10 },
    features: { schema_id: "test", schema_version: "1", values: { people_count_end: count, configured_capacity: 10 } },
    capacity_outlook: { state: count >= 10 ? "at_limit" : index < 3 ? "warming_up" : "no_projection" },
  }));
}

describe("capacity.v1 crossing explanations", () => {
  it("uses only the pre-crossing evidence from that zone, even at equal times", () => {
    const flat = capacityRows([9, 9, 9, 9, 10], "Flat");
    const down = capacityRows([11, 10, 9, 7, 10], "Down");
    const rising = capacityRows([8, 6, 7, 9, 10], "Mixed");
    rising[3].capacity_outlook = { state: "no_projection", rising_pairs: 4 };
    const rows = [...flat, ...down, ...rising].reverse();
    const before = JSON.stringify(rows);
    const events = capacityReview(rows);
    const explanation = (zone: string) => events.find(e => e.row.zone_id === zone)!.explanation;
    expect(events).toHaveLength(3);
    expect(explanation("Flat")).toContain("stayed at 9");
    expect(explanation("Down")).toContain("fell from 9 to 7");
    expect(explanation("Mixed")).toContain("4 of 6");
    expect(JSON.stringify(rows)).toBe(before);
  });

  it("distinguishes warm-up, incomplete history and unknown causes", () => {
    const rows = capacityRows([6, 7, 10]);
    expect(capacityReview(rows)[0].reason).toBe("warm_up");
    rows[1].capacity_outlook = { state: "no_projection" };
    expect(capacityReview(rows.slice(1))[0].reason).toBe("incomplete");
    expect(capacityReview(capacityRows([5, 6, 7, 9, 10]))[0].reason).toBe("unknown");
    expect(capacityReview(rows.map(row => ({ ...row, capacity_outlook: undefined })))).toEqual([]);
  });

  it("keeps an expired warning separate from the next crossing and clears it after that", () => {
    const rows = capacityRows([6, 7, 8, 9, 10, 8, 10]);
    rows[0].capacity_outlook = { state: "approaching", eta_s: 1, horizon_s: 2 };
    const events = capacityReview(rows);
    expect(events.map(e => e.outcome)).toEqual(["Not reached", "No advance warning", "No advance warning"]);
    expect(events[1].reason).toBe("expired");
    expect(events[1].explanation).toContain("3.0 s");
    expect(events[2].reason).toBe("not_rising");
  });

  it("credits only the earliest eligible warning and measures the timing difference", () => {
    const rows = capacityRows([5, 7, 9, 10, 8, 12]);
    for (const row of rows.slice(0, 3)) row.capacity_outlook = { state: "approaching", eta_s: 4, horizon_s: 5 };
    const events = capacityReview(rows);
    expect(events.map(e => e.outcome)).toEqual(["Reached", "Duplicate", "Duplicate", "No advance warning"]);
    expect(events[0].explanation).toContain("1.0 s earlier than estimated");
    expect(events[0].leadSeconds).toBe(3);
  });

  it("does not invent a crossing across a changed limit, missing evidence or time gap", () => {
    for (const issue of ["quality", "gap", "limit", "frame", "count", "missing"]) {
      const rows = capacityRows([6, 7, 10]);
      rows[0].capacity_outlook = { state: "approaching", horizon_s: 2, eta_s: 1 };
      if (issue === "quality") rows[1].data_quality.warnings = ["NO_DETECTIONS"];
      if (issue === "gap") rows[2].window.start_s += 0.1;
      if (issue === "limit") rows[2].features.values.configured_capacity = 9;
      if (issue === "frame") rows[1].data_quality.frames_decoded = 9;
      if (issue === "count") rows[1].features.values.people_count_end = null;
      if (issue === "missing") rows[1].capacity_outlook = undefined;
      const events = capacityReview(rows);
      expect(events.map(e => e.outcome)).toEqual(["Incomplete"]);
      expect(events[0].reason).toBe("incomplete");
    }
  });
});

function windowRow(zoneId: string, index: number, start: number, end: number): ZoneWindowResult {
  return {
    analysis_id: "an_test",
    run_id: "run_test",
    camera_id: "cam-1",
    zone_id: zoneId,
    window: { index, start_s: start, end_s: end },
    features: { schema_id: "test", schema_version: "1", values: {} },
    data_quality: { state: "OK" },
    assessment: {
      level: "INSUFFICIENT_DATA",
      assessment_status: "EXPERIMENTAL",
      reason_codes: ["NO_ELIGIBLE_SEVERITY_EVIDENCE"],
      policy: { id: "default", version: "1" },
    },
  };
}

describe("video window synchronization", () => {
  const first = windowRow("entry", 0, 0, 1);
  const second = windowRow("entry", 1, 1, 2);
  const otherZone = windowRow("stage", 0, 1, 2);

  it("uses inclusive starts, exclusive ends and an optional selected zone", () => {
    expect(windowAtTime([first, second], 0)).toBe(first);
    expect(windowAtTime([first, second], 1)).toBe(second);
    expect(windowAtTime([first, second], 2)).toBeNull();
    expect(windowAtTime([second, otherZone], 1.5, "stage")).toBe(otherZone);
  });

  it("sorts result rows without mutating the API response", () => {
    const input = [otherZone, second, first];
    expect(sortWindows(input)).toEqual([first, second, otherZone]);
    expect(input[0]).toBe(otherZone);
  });
});

describe("automatic count review", () => {
  function point(zone: string, i: number, count: number) {
    const row = windowRow(zone, i, i, i + 1);
    row.features.values.people_count_end = count;
    return row;
  }
  const rising = { evidence_id: "trend", model_id: "crowdguard-count-trend", label_space: "count_direction_v1",
    inference_status: "OK", probabilities: { RISING: 0.6, FALLING: 0.3, UNCHANGED: 0.1 } };

  it("ranks a rise separately from the peak and scores the next window for the same zone", () => {
    const first = point("door", 0, 8);
    first.model_evidence = [rising];
    const target = point("door", 1, 12);
    target.model_evidence = [rising];
    const review = countReview([first, point("stage", 0, 30), target, point("stage", 1, 31), point("door", 2, 12)]);
    expect(review.peak?.count).toBe(31);
    expect(review.rises.map(r => r.delta)).toEqual([4, 1]);
    expect(review.score).toEqual({ correct: 1, total: 2, unchanged: 1, ties: 0 });
    expect(review.forecasts.get(first)).toBeUndefined();
    expect(review.forecasts.get(target)).toBe("RISING");
  });

  it("does not bridge gaps, mixed runs, quality failures or cameras", () => {
    const first = point("door", 0, 1);
    first.model_evidence = [rising];
    const bad = point("door", 1, 100);
    bad.data_quality.warnings = ["NO_DETECTIONS"];
    const review = countReview([first, bad, { ...point("door", 1, 3), run_id: "other" },
      { ...point("door", 1, 4), camera_id: "camera-b" }, point("door", 2, 5)]);
    expect(review.skipped).toBe(1);
    expect(review.peak?.count).toBe(5);
    expect(review.rises).toEqual([]);
    expect(review.score.total).toBe(0);
  });

  it("abstains on tied probabilities and ignores unrelated evidence", () => {
    const first = point("hall", 0, 4);
    first.model_evidence = [{ ...rising, label_space: "other" }, { ...rising,
      probabilities: { RISING: 0.5, FALLING: 0.5, UNCHANGED: 0 } }];
    const review = countReview([first, point("hall", 1, 7)]);
    expect(review.score).toEqual({ correct: 0, total: 0, ties: 1, unchanged: 0 });
  });

  it("answers with the original peak, biggest increase, limit crossing and time-specific evidence", () => {
    const a = point("North Gate", 0, 10);
    const b = point("North Gate", 1, 28);
    b.features.values.configured_capacity = 20;
    const c = point("Hall", 0, 52);
    const rows = [a, c, b];
    expect(askVideo("When was it busiest?", rows, true).row).toBe(c);
    expect(askVideo('Peak in "North Gate"', rows, true).row).toBe(b);
    expect(askVideo('Count in "North Gate" at 0:01', rows, true).row).toBe(b);
    expect(askVideo("Which zone filled fastest?", rows, true).text).toContain("+18");
    expect(askVideo("Was a venue limit exceeded?", rows, true).text).toContain("8 above");
    expect(askVideo('Count in "North Gate" at 0:02', rows, true).row).toBeUndefined();
    expect(askVideo("Peak count in South", rows, true).row).toBeUndefined();
    expect(askVideo("Is the hall safe?", rows, true).row).toBeUndefined();
    expect(askVideo("Which zone reached High first?", rows, true).row).toBeUndefined();
  });

  it("finds actual recorded tiers and durations independently of the people count", () => {
    const rows = [point("Front", 0, 20), point("Back", 0, 40), point("Front", 1, 22)];
    rows[0].assessment.level = "MEDIUM";
    rows[1].assessment.level = "HIGH";
    rows[2].assessment.level = "MEDIUM";
    expect(askVideo("Which zone reached High first?", rows, true).row).toBe(rows[1]);
    expect(askVideo("Which zone stayed at Caution longest?", rows, true).text).toContain("2.0 seconds");
    expect(askVideo("First Critical", rows, true).row).toBeUndefined();
    expect(askVideo("When was the highest risk?", rows, true).row).toBe(rows[1]);
    expect(askVideo("When was it High or Critical?", rows, true).row).toBeUndefined();
  });
});
