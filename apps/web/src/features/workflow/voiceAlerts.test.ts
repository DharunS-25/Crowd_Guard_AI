import { expect, it } from "vitest";
import { FeedNumbers, type AlertMessage } from "./liveAlerts";
import { VoiceAlertQueue } from "./voiceAlerts";

function alert(level: AlertMessage["event"]["level"], zone: string): AlertMessage {
  return {
    id: zone, source: "Lobby recording", policy: "fixture", delayMs: 0,
    event: { end_s: 2, sequence: 1, zone_id: zone, level },
  };
}

function fixture() {
  const spoken: Array<{ text: string; finish: () => void }> = [];
  const queue = new VoiceAlertQueue();
  let cancellations = 0;
  const voice = {
    speak: (text: string, finish: () => void) => spoken.push({ text, finish }),
    cancel: () => {
      cancellations += 1;
      spoken.at(-1)?.finish();
    },
  };
  return { queue, spoken, voice, cancellations: () => cancellations };
}

it("speaks simultaneous alerts in order and announces interrupted messages after higher priorities", () => {
  const { queue, spoken, voice, cancellations } = fixture();
  queue.enqueue([alert("MEDIUM", "East"), alert("MEDIUM", "West")], voice);
  queue.enqueue([alert("HIGH", "Stairs"), alert("CRITICAL", "Lobby"), alert("HIGH", "North")], voice);
  expect(cancellations()).toBe(1);
  expect(spoken.map(item => item.text)).toEqual([
    "Caution, zone East, video Lobby recording",
    "Critical, zone Lobby, video Lobby recording",
  ]);
  spoken[0].finish();
  for (let index = 1; index <= 4; index += 1) spoken[index].finish();
  expect(spoken.map(item => item.text.split(",")[1])).toEqual([
    " zone East", " zone Lobby", " zone Stairs", " zone North", " zone East", " zone West",
  ]);
});

it("keeps feed numbers stable across reordered polls and speaks short source labels", () => {
  const ids = new FeedNumbers();
  const a = { analysis_id: "a" }, b = { analysis_id: "b" };
  expect([...ids.update([a, b]).values()]).toEqual([1, 2]);
  expect([...ids.update([b, a]).values()]).toEqual([2, 1]);
  const next = ids.update([b, { analysis_id: "c" }]);
  expect([...next.values()]).toEqual([2, 3]);
  const { queue, spoken, voice } = fixture();
  queue.enqueue([{ ...alert("CRITICAL", "North"), feedNumber: next.get("b") }], voice);
  expect(spoken[0].text).toBe("Critical, zone North, feed 2");
});

it("leaves same-priority playback uninterrupted and clears all pending speech on mute", () => {
  const { queue, spoken, voice, cancellations } = fixture();
  queue.enqueue([alert("HIGH", "East")], voice);
  queue.enqueue([alert("HIGH", "West"), alert("MEDIUM", "South")], voice);
  expect(cancellations()).toBe(0);
  expect(spoken).toHaveLength(1);
  queue.clear();
  expect(cancellations()).toBe(1);
  spoken[0].finish();
  expect(spoken).toHaveLength(1);
  queue.enqueue([alert("CRITICAL", "Lobby")], voice);
  expect(spoken.map(item => item.text.split(",")[1])).toEqual([" zone East", " zone Lobby"]);
});
