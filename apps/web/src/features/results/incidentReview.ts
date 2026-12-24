import type { IncidentReview, ResultsResponse, ZoneWindowResult } from "../../api";

export function formatRisk(level: string, densityTiers: boolean): string {
  if (level === "INSUFFICIENT_DATA") return "Insufficient data";
  if (!densityTiers) return level;
  return level === "MEDIUM" ? "Caution" : level[0] + level.slice(1).toLowerCase();
}

export function formatTime(seconds: number): string {
  const tenths = Math.round(seconds * 10);
  return `${Math.floor(tenths / 600)}:${((tenths % 600) / 10).toFixed(1).padStart(4, "0")}`;
}

export const reviewLabels = { open: "Open", follow_up: "Follow-up", reviewed: "Reviewed" };
const rank: Record<string, number> = { CRITICAL: 3, HIGH: 2, MEDIUM: 1 };
export type Item = { key: string; review: IncidentReview; row: ZoneWindowResult };

export function reviewQueue(result: ResultsResponse, reviews: IncidentReview[]): Item[] {
  const rows = new Map(result.windows.map(row => [JSON.stringify([row.zone_id, row.window.index]), row]));
  return reviews.map(review => {
    const key = JSON.stringify([review.zone_id, review.window_index]);
    const row = rows.get(key);
    if (!row || review.run_id !== result.run_id || !rank[row.assessment.level]) {
      throw new Error("The reviews do not match this recording.");
    }
    return { key, row, review };
  }).sort((a, b) =>
    Number(a.review.status === "reviewed") - Number(b.review.status === "reviewed") ||
    rank[b.row.assessment.level] - rank[a.row.assessment.level] ||
    a.row.window.end_s - b.row.window.end_s || a.row.zone_id.localeCompare(b.row.zone_id));
}

export function nextPending(items: Item[], key: string) {
  const at = items.findIndex(item => item.key === key);
  for (let offset = 1; offset < items.length; offset++) {
    const item = items[(at + offset) % items.length];
    if (item.review.status !== "reviewed") return item;
  }
}

const singleLine = (value: string) => value.replace(/\s+/g, " ").trim();

export function handoffText(result: ResultsResponse, items: Item[], densityTiers: boolean) {
  const pending = items.filter(item => item.review.status !== "reviewed").length;
  const unknown = result.windows.filter(row => row.assessment.level === "INSUFFICIENT_DATA").length;
  return [
    "CrowdGuard · Private incident handoff",
    singleLine(result.source.display_name),
    `Run ${result.run_id} · ${result.policy.id} ${result.policy.version} · ${result.policy.assessment_status}`,
    `Exported ${new Date().toISOString()} · Times are relative to the video`,
    `${pending} pending · ${items.length - pending} reviewed · ${unknown} zone window${unknown === 1 ? "" : "s"} with insufficient data`,
    "Review status records operator work. It does not establish whether a zone is safe.",
    ...items.flatMap(({ review, row }) => [
      "",
      `[${reviewLabels[review.status]}] ${singleLine(row.zone_id)} · ${formatRisk(row.assessment.level, densityTiers)} · ${formatTime(row.window.start_s)}–${formatTime(row.window.end_s)}`,
      `${row.assessment.assessment_status} · Data quality ${row.data_quality.state}`,
      ...(review.note ? ["Operator note · " + singleLine(review.note)] : []),
      ...(review.updated_at ? ["Last update · " + review.updated_at] : []),
    ]),
    "",
  ].join("\n");
}
