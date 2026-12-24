import type { CapacityOutlook, ZoneWindowResult } from "../../api";
import { reading } from "./countReview";

const EPS = 1e-6;
const seconds = (value: number) => `${value.toFixed(1)} s`;

export function outlookText(outlook: CapacityOutlook): string {
  switch (outlook.state) {
    case "approaching":
      if (!outlook.eta_s) return "Estimate unavailable";
      return `Limit projected in ~${seconds(outlook.eta_s)}` +
        (outlook.rising_pairs == null ? "" : ` · ${outlook.rising_pairs}/6 rising comparisons`);
    case "at_limit": return "At or above limit";
    case "missing_limit": return "No documented limit";
    case "unreliable": return "Count or timing unreliable";
    case "warming_up": return "Collecting four readings";
    default: return "No near-term projection";
  }
}

export type Outcome = "Reached" | "Duplicate" | "Not reached" | "Incomplete" | "No advance warning";
type Reason = "warm_up" | "not_rising" | "inconsistent" | "incomplete" | "expired" | "unknown" |
  "outside_horizon" | "matched" | "duplicate";
type Explanation = { reason: Reason; explanation: string };
type Event = Explanation & { row: ZoneWindowResult; outcome: Outcome; leadSeconds?: number };
type Sample = { row: ZoneWindowResult; count: number; limit: number; outlook: CapacityOutlook };

export function outcomeText(row: ZoneWindowResult, outcome: Outcome) {
  const horizon = row.capacity_outlook?.horizon_s;
  return outcome === "No advance warning" || !horizon ? outcome : `${outcome} · ${seconds(horizon)} horizon`;
}

function sample(row: ZoneWindowResult): Sample | null {
  const observation = reading(row);
  const limit = row.features.values.configured_capacity;
  const outlook = row.capacity_outlook;
  if (!observation || !row.data_quality.frames_expected || row.data_quality.warnings?.includes("CAPACITY_UNCONFIGURED") ||
      typeof limit !== "number" || !Number.isSafeInteger(limit) || limit <= 0 ||
      !outlook || outlook.state === "missing_limit" || outlook.state === "unreliable") return null;
  return { row, count: observation.count, limit, outlook };
}

// Only the evidence available before the crossing can explain a withheld projection.
function missedReason(last: Sample, previous?: Sample, expiredAt?: number): Explanation {
  const { outlook, count, limit } = last;
  if (expiredAt != null) return { reason: "expired",
    explanation: `The previous forecast expired at ${seconds(expiredAt)}, before this crossing.` };
  if (outlook.state === "warming_up") return { reason: "warm_up",
    explanation: "Warm-up was still in progress. The forecast needs four consecutive readings." };
  if (!previous) return { reason: "incomplete",
    explanation: "Incomplete evidence. The preceding count comparison is unavailable." };
  if (outlook.state === "no_projection") {
    if (count <= previous.count) return { reason: "not_rising",
      explanation: count === previous.count ? `The last two counts stayed at ${count}.` :
        `The last count fell from ${previous.count} to ${count}.` };
    if (outlook.rising_pairs != null && outlook.rising_pairs < 5) return { reason: "inconsistent",
      explanation: `Inconsistent trend. Only ${outlook.rising_pairs} of 6 comparisons rose. The forecast requires 5.` };
    if (outlook.rising_pairs != null && outlook.rising_pairs >= 5 && outlook.rate_per_s &&
        outlook.rate_per_s > 0 && outlook.horizon_s && (limit - count) / outlook.rate_per_s > outlook.horizon_s + EPS) {
      return { reason: "outside_horizon",
        explanation: `The recorded growth rate put the limit beyond the ${seconds(outlook.horizon_s)} forecast horizon.` };
    }
  }
  return { reason: "unknown", explanation: "Reason unknown. The saved readings do not explain the missing warning." };
}

function reviewSegment(samples: Sample[], events: Event[]) {
  // Pending warnings close at the first crossing or at their own deadline.
  // The oldest still-active warning earns credit, as in the offline benchmark.
  let pending: Sample[] = [];
  let expiredAt: number | undefined;
  for (let i = 0; i < samples.length; i++) {
    const current = samples[i];
    const prior = samples[i - 1];
    const time = current.row.window.end_s;
    const crossing = prior && prior.count < prior.limit && current.count >= current.limit;
    let credited = false;
    pending = pending.filter(({ row, outlook }) => {
      const deadline = row.window.end_s + outlook.horizon_s!;
      if (time > deadline + EPS) {
        events.push(incomplete(row));
      } else if (crossing) {
        const leadSeconds = time - row.window.end_s;
        const delta = leadSeconds - outlook.eta_s!;
        const timing = Math.abs(delta) < 0.05 ? "as estimated" :
          `${seconds(Math.abs(delta))} ${delta < 0 ? "earlier" : "later"} than estimated`;
        events.push({ row, leadSeconds, outcome: credited ? "Duplicate" : "Reached",
          reason: credited ? "duplicate" : "matched",
          explanation: credited ? `An earlier warning already covers the crossing at ${seconds(time)}.` :
            `The count reached the limit at ${seconds(time)}, ${timing}. The warning came ${seconds(leadSeconds)} before the crossing.` });
        credited = true;
      } else if (time >= deadline - EPS) {
        expiredAt = deadline;
        events.push({ row, outcome: "Not reached", reason: "expired",
          explanation: `The forecast expired at ${seconds(deadline)} with the count still below the limit.` });
      } else return true;
      return false;
    });
    if (crossing) {
      if (!credited) {
        const cause = missedReason(prior, samples[i - 2], expiredAt);
        events.push({ row: current.row, outcome: "No advance warning", reason: cause.reason,
          explanation: `${cause.explanation} Count at ${seconds(prior.row.window.end_s)} was ${prior.count}, then ${current.count} at the crossing. Limit ${current.limit}.` });
      }
      expiredAt = undefined;
    }
    const { outlook } = current;
    if (outlook.state === "approaching" && current.count < current.limit) {
      if (outlook.eta_s && outlook.horizon_s && outlook.eta_s <= outlook.horizon_s + EPS) pending.push(current);
      else events.push(incomplete(current.row));
    }
  }
  for (const warning of pending) events.push(incomplete(warning.row));
}

function incomplete(row: ZoneWindowResult): Event {
  return { row, outcome: "Incomplete", reason: "incomplete",
    explanation: "Incomplete evidence. The forecast or its follow-up readings are missing or unreliable." };
}

export function capacityReview(windows: ZoneWindowResult[]): Event[] {
  const groups = new Map<string, ZoneWindowResult[]>();
  for (const row of windows) {
    const key = JSON.stringify([row.analysis_id, row.run_id, row.camera_id, row.zone_id]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(row);
  }
  const events: Event[] = [];
  for (const rows of groups.values()) {
    rows.sort((a, b) => a.window.index - b.window.index);
    let segment: Sample[] = [];
    for (const row of rows) {
      const current = sample(row);
      const last = segment.at(-1);
      if (last && (!current || last.limit !== current.limit ||
          row.window.index !== last.row.window.index + 1 || row.window.end_s <= last.row.window.end_s ||
          Math.abs(row.window.start_s - last.row.window.end_s) > EPS)) {
        reviewSegment(segment, events);
        segment = [];
      }
      if (current) segment.push(current);
    }
    reviewSegment(segment, events);
  }
  return events.sort((a, b) => a.row.window.end_s - b.row.window.end_s);
}
