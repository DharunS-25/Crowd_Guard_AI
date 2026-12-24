import type { LiveMonitor } from "../../api";

type Job = LiveMonitor["jobs"][number];
export type LiveEvent = NonNullable<Job["snapshot"]>["events"][number];
export const levelNames = { LOW: "Low", MEDIUM: "Caution", HIGH: "High", CRITICAL: "Critical", INSUFFICIENT_DATA: "Insufficient data" };
export const alertPriority = { CRITICAL: 3, HIGH: 2, MEDIUM: 1, LOW: 0, INSUFFICIENT_DATA: 0 };

export function describeEvent(event: LiveEvent) {
  const facts: string[] = [];
  if (event.previous_level && event.previous_level !== "INSUFFICIENT_DATA") {
    facts.push(levelNames[event.previous_level] + " → " + levelNames[event.level]);
  } else {
    facts.push("Entered " + levelNames[event.level]);
  }
  if (event.density != null) facts.push(event.density.toFixed(2) + " people/m²");
  if (event.people != null) {
    facts.push(event.people + " tracked" + (event.capacity == null ? "" : " / limit " + event.capacity));
  }
  const rules = event.matched_signals?.map(rule => rule.replaceAll("_", " "));
  if (rules?.length) facts.push("Matched " + rules.join(", "));
  return facts.join(" · ");
}

export interface AlertMessage {
  id: string;
  source: string;
  feedNumber?: number;
  policy: string;
  event: LiveEvent;
  delayMs: number | null;
}

// Keep a bounded cursor across reconnects and temporary gaps in worker leases.
// Each new worker attempt has its own run ID and starts its own sequence.
// Names can collide and a job may move between cards. Keep a stable, short
// spoken number for each active analysis without retaining old filenames.
export class FeedNumbers {
  private next = 1;
  private active = new Map<string, number>();

  update(jobs: Pick<Job, "analysis_id">[]): ReadonlyMap<string, number> {
    const current = new Map<string, number>();
    for (const job of jobs) {
      current.set(job.analysis_id, this.active.get(job.analysis_id) ?? this.next++);
    }
    this.active = current;
    return current;
  }
}

export function collectAlerts(data: LiveMonitor, seen: Map<string, number>, now: number,
  feeds?: ReadonlyMap<string, number>): AlertMessage[] {
  const alerts: AlertMessage[] = [];
  for (const job of data.jobs) {
    const snap = job.snapshot;
    if (!snap || !job.lease_active) continue;
    const key = JSON.stringify([job.analysis_id, snap.run_id]);
    const previous = seen.get(key);
    let cursor = previous ?? 0;
    for (const event of snap.events) {
      if (event.sequence <= cursor) continue;
      cursor = event.sequence;
      if (!alertPriority[event.level]) continue;
      const delayMs = event.emitted_at_ms == null ? null : (snap.server_time_ms ?? now) - event.emitted_at_ms;
      // On first connection, avoid replaying the whole event history. Old
      // observations remain in Recent alerts, even after a long disconnection.
      if (previous == null && event.end_s !== snap.window_end_s && delayMs == null) continue;
      if (delayMs != null && delayMs > 10_000) continue;
      alerts.push({ id: key + ":" + event.sequence, source: job.display_name, policy: snap.policy,
        feedNumber: feeds?.get(job.analysis_id),
        event, delayMs: delayMs != null && delayMs >= 0 ? delayMs : null });
    }
    seen.delete(key);
    seen.set(key, cursor);
  }
  while (seen.size > 64) seen.delete(seen.keys().next().value!);
  return alerts.sort((a, b) => alertPriority[b.event.level] - alertPriority[a.event.level] ||
    b.event.sequence - a.event.sequence);
}

export function alertTitle({ event }: AlertMessage) {
  return levelNames[event.level] + " · " + event.zone_id + " · video " + event.end_s.toFixed(1) + " s";
}
