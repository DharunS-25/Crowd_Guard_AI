import type { ZoneWindowResult } from "../../api";

const priority = { CRITICAL: 3, HIGH: 2, MEDIUM: 1 };
type RiskInterval = { zone: string; start: number; end: number; level: keyof typeof priority };
type AlertRow = Pick<ZoneWindowResult, "zone_id" | "window"> & {
  assessment: Pick<ZoneWindowResult["assessment"], "level">;
};

export function riskIntervals(windows: readonly AlertRow[]): RiskInterval[] {
  const rows = windows.filter(row => row.assessment.level !== "LOW")
    .sort((a, b) => a.zone_id.localeCompare(b.zone_id) || a.window.start_s - b.window.start_s);
  const intervals: RiskInterval[] = [];
  for (const { zone_id, window, assessment: { level } } of rows) {
    if (level !== "MEDIUM" && level !== "HIGH" && level !== "CRITICAL") continue;
    const previous = intervals.at(-1);
    if (previous?.zone === zone_id && previous.level === level && Math.abs(previous.end - window.start_s) < 1e-6) {
      previous.end = window.end_s;
    } else {
      intervals.push({ zone: zone_id, start: window.start_s, end: window.end_s, level });
    }
  }
  return intervals.sort((a, b) => priority[b.level] - priority[a.level] ||
    a.start - b.start || a.zone.localeCompare(b.zone));
}

export function cautionEntries(intervals: readonly RiskInterval[], previous: number | null, time: number) {
  return intervals.filter(({ start, end, level }) => level === "MEDIUM" && (
    previous === null || time < previous ? start <= time && time < end : previous < start && start <= time
  ));
}

export function playCautionTone(context: AudioContext, clip?: AudioBuffer) {
  if (clip) {
    const source = context.createBufferSource();
    source.buffer = clip;
    source.connect(context.destination);
    source.onended = () => source.disconnect();
    source.start(0, 0, Math.min(3, clip.duration));
    return source;
  }
  const now = context.currentTime;
  for (const offset of [0, 0.17]) {
    const start = now + offset;
    const oscillator = context.createOscillator();
    const envelope = context.createGain();
    oscillator.frequency.value = 740;
    envelope.gain.setValueAtTime(0.001, start);
    envelope.gain.exponentialRampToValueAtTime(0.18, start + 0.02);
    envelope.gain.exponentialRampToValueAtTime(0.001, start + 0.12);
    oscillator.connect(envelope).connect(context.destination);
    oscillator.onended = () => {
      oscillator.disconnect();
      envelope.disconnect();
    };
    oscillator.start(start);
    oscillator.stop(start + 0.13);
  }
}
