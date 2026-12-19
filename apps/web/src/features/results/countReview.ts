import type { ZoneWindowResult } from "../../api";

const directions = ["RISING", "UNCHANGED", "FALLING"] as const;
type Direction = typeof directions[number];
type Reading = { row: ZoneWindowResult; count: number };
type Change = { from: Reading; to: Reading; delta: number };

function prediction(row: ZoneWindowResult): Direction | "tie" | null {
  const item = row.model_evidence?.find(e => e.model_id === "crowdguard-count-trend" &&
    e.label_space === "count_direction_v1" && e.inference_status === "OK");
  const values = item?.probabilities;
  if (!values || directions.some(d => !Number.isFinite(values[d]))) return null;
  const best = Math.max(...directions.map(d => values[d]));
  const leaders = directions.filter(d => values[d] === best);
  return leaders.length === 1 ? leaders[0] : "tie";
}

export function reading(row: ZoneWindowResult): Reading | null {
  const { state, warnings, frames_expected, frames_decoded } = row.data_quality;
  const count = row.features.values.people_count_end;
  if (state !== "OK" || warnings?.some(w => ["NO_DETECTIONS", "FRAMES_DROPPED", "FPS_FALLBACK_USED"].includes(w)) ||
      (frames_expected != null && (frames_expected <= 0 || frames_expected !== frames_decoded)) ||
      typeof count !== "number" || !Number.isSafeInteger(count) || count < 0) return null;
  return { row, count };
}

function adjacent(a: ZoneWindowResult, b: ZoneWindowResult) {
  const x = a.window, y = b.window;
  return x.index + 1 === y.index && Math.abs(x.end_s - y.start_s) < 1e-6 &&
    Math.abs((x.end_s - x.start_s) - (y.end_s - y.start_s)) < 1e-6;
}

/** Input is the complete, time-sorted result. Compare forecasts only with the
 * next matching observation, never with their own input or across a gap. */
export function countReview(rows: ZoneWindowResult[]) {
  const latest = new Map<string, Reading>();
  const increases = new Map<string, Change>();
  const score = { correct: 0, total: 0, unchanged: 0, ties: 0 };
  let peak: Reading | null = null;
  let skipped = 0;
  const forecasts = new Map<ZoneWindowResult, Direction | "tie">();
  for (const row of rows) {
    const current = reading(row);
    if (!current) { skipped++; continue; }
    const key = JSON.stringify([row.analysis_id, row.run_id, row.camera_id, row.zone_id]);
    const prior = latest.get(key);
    if (!peak || current.count > peak.count) peak = current;
    if (prior && adjacent(prior.row, row)) {
      const delta = current.count - prior.count;
      if (delta > (increases.get(key)?.delta ?? 0)) {
        increases.set(key, { from: prior, to: current, delta });
      }
      const predicted = prediction(prior.row);
      if (predicted) {
        forecasts.set(row, predicted);
        if (predicted === "tie") score.ties++;
        else {
          score.total++;
          if (delta === 0) score.unchanged++;
          if (predicted === (delta === 0 ? "UNCHANGED" : delta > 0 ? "RISING" : "FALLING")) score.correct++;
        }
      }
    }
    latest.set(key, current);
  }
  const rises = [...increases.values()].sort((a, b) => b.delta - a.delta ||
    a.to.row.window.end_s - b.to.row.window.end_s);
  return { peak, rises, score, skipped, forecasts };
}
