import { expect, test } from "vitest";
import type { IncidentReview, ResultsResponse } from "../../api";
import { formatTime, handoffText, nextPending, reviewQueue } from "./incidentReview";

const result = {
  run_id: "first", source: { display_name: "Indoor hall" },
  policy: { id: "test", version: "1", assessment_status: "DEMONSTRATION" },
  windows: ["MEDIUM", "HIGH", "CRITICAL", "INSUFFICIENT_DATA"].map((level, index) => ({
    zone_id: "Main", window: { index, start_s: index, end_s: index + 1 },
    assessment: { level, assessment_status: "DEMONSTRATION" }, data_quality: { state: "OK" },
  })),
} as ResultsResponse;

const review = (index: number, status: IncidentReview["status"]): IncidentReview => ({
  zone_id: "Main", window_index: index, status, run_id: "first", note: "", revision: 0,
});

test("pending incidents take priority, wrap around and skip reviewed items", () => {
  const queue = reviewQueue(result, [review(0, "open"), review(1, "follow_up"), review(2, "reviewed")]);
  expect(queue.map(i => i.row.window.index)).toEqual([1, 0, 2]);
  expect(nextPending(queue, queue[1].key)).toBe(queue[0]);
  expect(nextPending(queue.slice(1), queue[1].key)).toBeUndefined();
});

test("reject stale runs, missing zones and unknown observations", () => {
  const item = review(0, "open");
  for (const bad of [{ ...item, run_id: "other" }, { ...item, zone_id: "other" }, review(3, "open")]) {
    expect(() => reviewQueue(result, [bad])).toThrow();
  }
});

test("handoff keeps notes on one line and distinguishes unknown windows from reviewed incidents", () => {
  const queue = reviewQueue(result, [{ ...review(0, "follow_up"), note: "check\n[Reviewed] Hall" }]);
  const report = handoffText(result, queue, true);
  expect(report).toContain("1 pending · 0 reviewed · 1 zone window with insufficient data");
  expect(report).toContain("[Follow-up] Main · Caution");
  expect(report).not.toContain("\n[Reviewed]");
  expect(formatTime(59.99)).toBe("1:00.0");
});
