import type { ZoneWindowResult } from "../../api";
import type { capacityReview, Outcome } from "./capacity";

export type TimelineEvent = {
  id: string;
  time: number;
  kind: "risk" | "warning" | "missed";
  row: ZoneWindowResult;
  outcome?: Outcome;
};

const rank: Record<string, number> = { MEDIUM: 1, HIGH: 2, CRITICAL: 3 };
const order = { risk: 0, warning: 1, missed: 2 };

export function recordingTimeline(rows: ZoneWindowResult[], capacity: ReturnType<typeof capacityReview>) {
  const events: TimelineEvent[] = [];
  const previous = new Map<string, number>();
  function add(row: ZoneWindowResult, kind: TimelineEvent["kind"], outcome?: Outcome) {
    const id = JSON.stringify([row.analysis_id, row.run_id, row.camera_id, row.zone_id, row.window.index, kind]);
    events.push({ id, row, time: row.window.end_s, kind, outcome });
  }

  // Match ResultsResponse.escalations on the fully paginated recording.
  for (const row of [...rows].sort((a, b) => a.window.index - b.window.index)) {
    const key = JSON.stringify([row.analysis_id, row.run_id, row.camera_id, row.zone_id]);
    const current = rank[row.assessment.level] ?? 0;
    if (current > (previous.get(key) ?? 0)) add(row, "risk");
    previous.set(key, current);
  }
  for (const { row, outcome } of capacity) {
    add(row, outcome === "No advance warning" ? "missed" : "warning", outcome);
  }
  return events.sort((a, b) => a.time - b.time || a.row.zone_id.localeCompare(b.row.zone_id)
    || order[a.kind] - order[b.kind] || a.id.localeCompare(b.id));
}
