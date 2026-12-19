import type { CapacityOutlook, ZoneWindowResult } from "../../api";

export function outlookText(outlook: CapacityOutlook): string {
  switch (outlook.state) {
    case "approaching":
      return `Limit projected in ~${outlook.eta_s?.toFixed(1)} s · ${outlook.rising_pairs}/6 rising comparisons`;
    case "at_limit": return "At or above limit";
    case "missing_limit": return "No documented limit";
    case "unreliable": return "Count or timing unreliable";
    case "warming_up": return "Collecting four readings";
    default: return "No near-term projection";
  }
}

export type Outcome = "Reached" | "Not reached" | "Incomplete" | "No advance warning";

export function outcomeText(row: ZoneWindowResult, outcome: Outcome) {
  if (outcome === "No advance warning") return outcome;
  return `${outcome} · ${row.capacity_outlook!.horizon_s!.toFixed(1)} s horizon`;
}

export function capacityReview(windows: ZoneWindowResult[]) {
  const groups = new Map<string, ZoneWindowResult[]>();
  for (const row of windows) {
    const key = JSON.stringify([row.analysis_id, row.run_id, row.camera_id, row.zone_id]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(row);
  }
  const events: { row: ZoneWindowResult; outcome: Outcome }[] = [];
  for (const rows of groups.values()) {
    const covered = new Set<ZoneWindowResult>();
    rows.sort((a, b) => a.window.index - b.window.index);
    rows.forEach((row, index) => {
      const estimate = row.capacity_outlook;
      const prior = rows[index - 1];
      // Include abrupt crossings and warm-up misses. Do not infer a crossing
      // when the recording starts above its limit or the previous count is missing.
      if (estimate?.state === "at_limit" && !covered.has(row) && prior &&
          ["warming_up", "no_projection", "approaching"].includes(prior.capacity_outlook?.state ?? "") &&
          prior.features.values.configured_capacity === row.features.values.configured_capacity &&
          row.window.index === prior.window.index + 1 &&
          Math.abs(row.window.start_s - prior.window.end_s) <= 1e-6) {
        events.push({ row, outcome: "No advance warning" });
      }
      if (estimate?.state !== "approaching" || !estimate.horizon_s) return;
      const until = row.window.end_s + estimate.horizon_s;
      let outcome: Outcome = "Incomplete";
      for (let i = index + 1; i < rows.length; i++) {
        const target = rows[i];
        const previous = rows[i - 1].window;
        const state = target.capacity_outlook?.state;
        if (!state || ["unreliable", "missing_limit", "warming_up"].includes(state) ||
            target.features.values.configured_capacity !== row.features.values.configured_capacity ||
            target.window.index !== previous.index + 1 ||
            Math.abs(target.window.start_s - previous.end_s) > 1e-6 ||
            target.window.end_s > until + 1e-6) break;
        if (state === "at_limit") { outcome = "Reached"; covered.add(target); break; }
        if (target.window.end_s >= until - 1e-6) { outcome = "Not reached"; break; }
      }
      events.push({ row, outcome });
    });
  }
  return events.sort((a, b) => a.row.window.end_s - b.row.window.end_s);
}
