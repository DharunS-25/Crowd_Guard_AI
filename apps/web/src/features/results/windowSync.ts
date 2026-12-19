import type { ZoneWindowResult } from "../../api";

export function occupancySummary(row: ZoneWindowResult | null): string | null {
  if (!row) return null;
  const { configured_capacity: limit, people_count_end: count } = row.features.values;
  if (typeof limit !== "number" || !Number.isSafeInteger(limit) || limit <= 0 ||
      typeof count !== "number" || !Number.isSafeInteger(count) || count < 0) return null;
  const difference = count - limit;
  const comparison = difference === 0 ? "At limit" : `${Math.abs(difference)} ${difference > 0 ? "above" : "below"} limit`;
  return `${row.zone_id} · ${count} detected at window end / ${limit} venue limit · ${comparison}`;
}

/** Select the row that describes the video instant; window starts are inclusive and ends exclusive. */
export function windowAtTime(
  windows: ZoneWindowResult[],
  timeSeconds: number,
  zoneId?: string,
): ZoneWindowResult | null {
  return windows.find((item) =>
    (!zoneId || item.zone_id === zoneId) &&
    item.window.start_s <= timeSeconds && timeSeconds < item.window.end_s
  ) ?? null;
}

export function sortWindows(windows: ZoneWindowResult[]): ZoneWindowResult[] {
  return [...windows].sort((left, right) =>
    left.window.start_s - right.window.start_s ||
    left.zone_id.localeCompare(right.zone_id) ||
    left.window.index - right.window.index
  );
}
