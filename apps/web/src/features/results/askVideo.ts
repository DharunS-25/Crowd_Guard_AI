import type { ZoneWindowResult } from "../../api";
import { riskIntervals } from "./cautionAlerts";
import { countReview, reading } from "./countReview";

export interface VideoAnswer {
  text: string;
  row?: ZoneWindowResult;
  atEnd?: boolean;
}

const help = "Ask about peak counts, the largest increase, venue limits or a recorded tier. For a specific zone, put its exact name in quotes.";
const tierNames = { LOW: "Low", MEDIUM: "Caution", HIGH: "High", CRITICAL: "Critical", INSUFFICIENT_DATA: "Insufficient data" };

/** Deterministic queries against the time-sorted, fully loaded result. The
 * answer links to the exact row that supplied it. No prompt leaves the tab. */
export function askVideo(question: string, rows: ZoneWindowResult[], densityTiers: boolean): VideoAnswer {
  let q = question.trim().toLowerCase().replace(/[?.!]+$/, "").replace(/\s+/g, " ");
  if (!q || /\b(safe|dangerous|evacuat\w*|should|will|predict\w*|why|tomorrow|panic|cause|recommend\w*)\b/.test(q)) {
    return { text: "I can search recorded measurements only. " + help };
  }
  const zones = [...new Set(rows.map(row => row.zone_id))];
  const quoted = [...q.matchAll(/["“]([^"”]+)["”]/g)];
  if (quoted.length > 1) return { text: "Search one zone at a time." };
  const requested = quoted[0]?.[1];
  const matches = zones.filter(zone => {
    const name = zone.toLowerCase();
    if (requested) return requested === name;
    const tokens = q.split(/[\s,]+/);
    if (name.length === 1) return tokens.some((token, i) => token === name && tokens[i - 1] === "zone");
    return (" " + q + " ").includes(" " + name + " ");
  });
  if (matches.length > 1) return { text: "More than one zone matched. Quote one exact zone name." };
  const zone = matches[0];
  // "Which zone stayed…" is a question about all zones, not a request for
  // a zone named "stayed". Keep unrecognized explicit zone requests scoped.
  const unscoped = q.replace(/\b(?:which|what|any|a|each) zone\b/g, "area");
  if (zone) {
    const phrase = quoted[0]?.[0] ?? (zone.length === 1 ? "zone " : "") + zone.toLowerCase();
    q = (" " + q + " ").replace(" " + phrase + " ", " matchedzone ");
  } else if (requested || /\bzone\s+\S+/.test(unscoped) ||
    /\bin (?!the (?:video|hall|recording)\b|this video\b|any zone\b|each zone\b|all zones\b)\S+/.test(q)) {
    return { text: "Zone not found. Available zones include " + zones.slice(0, 6).join(", ") + "." };
  }
  const scoped = zone ? rows.filter(row => row.zone_id === zone) : rows;
  const scope = zone ? " in " + zone : " across the recorded zones";
  const tierMatches = [
    [/\bcritical\b/, "CRITICAL"], [/\bhigh\b/, "HIGH"], [/\b(?:caution|medium)\b/, "MEDIUM"],
    [/\blow\b/, "LOW"], [/\b(?:insufficient|unknown|missing)\b/, "INSUFFICIENT_DATA"],
  ] as const;
  const tiers = tierMatches.filter(([pattern]) => pattern.test(q));
  const tier = tiers[0]?.[1];
  const label = (level: keyof typeof tierNames) => densityTiers ? tierNames[level] :
    level === "INSUFFICIENT_DATA" ? tierNames[level] : level;
  if (tiers.length > 1 || /\b(before|after|between|average|total|how often|how many times|how long)\b/.test(q)) {
    return { text: "Try one tier or one timestamp at a time. " + help };
  }
  const time = q.match(/\b(?:at\s+)?(?:(\d+):([0-5]\d(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?))\b/);
  if (time) {
    const seconds = time[3] ? Number(time[3]) : Number(time[1]) * 60 + Number(time[2]);
    const instant = scoped.filter(r => r.window.start_s <= seconds && seconds < r.window.end_s);
    if (!instant.length) return { text: "No recorded interval covers that time" + scope + "." };
    if (instant.length > 1) return { text: "Quote a zone name for that time, for example “" + instant[0].zone_id + "”." };
    const row = instant[0];
    const point = reading(row);
    return { row, text: row.zone_id + " · " + label(row.assessment.level) + " · " +
      (point ? point.count + " tracked at the end of this interval." : "No reliable count for this interval.") };
  }
  if (/\d+:\d+|\bat \d+/.test(q)) return { text: "Use a timestamp such as 0:07 or 7s." };
  if (tier || /\b(highest risk|worst|most severe)\b/.test(q)) {
    const intervals = riskIntervals(scoped);
    const level = tier ?? intervals[0]?.level;
    if (!level) return { text: "No elevated tier recorded" + scope + ". Missing observations cannot establish safety." };
    if (q.includes("longest")) {
      const best = intervals.filter(item => item.level === level)
        .sort((a, b) => (b.end - b.start) - (a.end - a.start))[0];
      if (!best) return { text: "No matching elevated interval. Try Caution, High or Critical." };
      const row = scoped.find(r => r.zone_id === best.zone && r.window.start_s === best.start);
      return { row, text: best.zone + " stayed at " + label(level) + " for " + (best.end - best.start).toFixed(1) + " seconds." };
    }
    const last = /\b(last|latest)\b/.test(q);
    const row = scoped.filter(r => r.assessment.level === level).at(last ? -1 : 0);
    if (!row) return { text: "No " + label(level) + " interval recorded" + scope + ". Missing data cannot rule it out." };
    return { row, text: (last ? "Last" : "First") + " recorded " + label(level) + " interval · " + row.zone_id + "." };
  }
  if (/\b(capacity|limit|overcrowded)\b/.test(q)) {
    let comparable = false;
    for (const row of scoped) {
      const limit = row.features.values.configured_capacity;
      const point = reading(row);
      if (!point || typeof limit !== "number" || !Number.isSafeInteger(limit) || limit <= 0) continue;
      comparable = true;
      if (point.count > limit) return { row, atEnd: true, text: row.zone_id + " had " + point.count +
        " tracked people, " + (point.count - limit) + " above its recorded limit of " + limit + "." };
    }
    return { text: comparable ? "No count above a configured limit in comparable windows" + scope + "." :
      "No reliable counts paired with a venue limit" + scope + ". Enter a sourced limit during zone setup." };
  }
  const { peak, rises } = countReview(scoped);
  if (/\b(increase|jump|rise|grew|growth|fastest|surge|spike)\b/.test(q)) {
    const rise = rises[0];
    if (!rise) return { text: "No increase found between comparable consecutive counts" + scope + "." };
    return { row: rise.to.row, text: "Largest tracked increase · " + rise.to.row.zone_id + " rose from " +
      rise.from.count + " to " + rise.to.count + " (+" + rise.delta + ")." };
  }
  if (/\b(peak|busiest|most people|highest count|largest crowd|maximum count)\b/.test(q)) {
    if (!peak) return { text: "No reliable count recorded" + scope + "." };
    return { row: peak.row, atEnd: true, text: "Peak tracked count · " + peak.count + " people in " + peak.row.zone_id + "." };
  }
  return { text: help };
}
