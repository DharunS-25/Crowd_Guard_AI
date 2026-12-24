import { expect, it } from "vitest";
import type { ZoneConfigResponse } from "../../api";
import { cameraMapIssue, latestCameraMaps, sameCameraView } from "./cameraZones";

const reference = { fingerprint: "0".repeat(64), width: 640, height: 360 };
const config = {
  camera_id: "lobby", id: "saved", version: 1, name: "Lobby map", sha256: "test-digest",
  zones: [], created_at: "2026-01-01T00:00:00Z", camera_reference: reference,
} satisfies ZoneConfigResponse;

it("allows small frame differences while rejecting different dimensions or a changed view", () => {
  expect(sameCameraView(reference, { ...reference, fingerprint: "f".repeat(16) + "0".repeat(48) })).toBe(true);
  expect(sameCameraView(reference, { ...reference, fingerprint: "f".repeat(16) + "1" + "0".repeat(47) })).toBe(false);
  expect(sameCameraView(reference, { ...reference, width: 320 })).toBe(false);
  expect(cameraMapIssue(null, config)).toMatch(/clear, stable/);
  expect(cameraMapIssue({ ...reference, sampled_frames: 5, flags: ["view_changed"] }, config)).toMatch(/clear, stable/);
  expect(cameraMapIssue({ ...reference, sampled_frames: 5, flags: [] }, config)).toBe("");
});

it("selects the latest explicitly saved camera map and ignores ordinary analysis geometry", () => {
  const latest = { ...config, id: "latest", created_at: "2026-01-02T00:00:00Z" };
  const ordinary = { ...config, id: "ordinary", created_at: "2026-01-03T00:00:00Z", camera_reference: null };
  expect([...latestCameraMaps([latest, config, ordinary])]).toEqual([["lobby", latest]]);
});
