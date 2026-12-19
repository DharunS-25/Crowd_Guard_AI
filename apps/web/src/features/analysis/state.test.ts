import { describe, expect, it } from "vitest";

import { isTerminalStatus, shouldPoll, statusLabel } from "./state";

describe("analysis lifecycle display", () => {
  it("polls every active server state and stops at ready or terminal states", () => {
    expect((["awaiting_upload", "validating", "queued", "processing"] as const).every(shouldPoll)).toBe(true);
    expect((["ready", "completed", "failed", "cancelled"] as const).some(shouldPoll)).toBe(false);
  });

  it("marks only completed, failed and cancelled as terminal", () => {
    expect(isTerminalStatus("completed")).toBe(true);
    expect(isTerminalStatus("failed")).toBe(true);
    expect(isTerminalStatus("cancelled")).toBe(true);
    expect(isTerminalStatus("processing")).toBe(false);
  });

  it("uses operator-friendly labels for lifecycle states", () => {
    expect(statusLabel("validating")).toBe("Checking video");
    expect(statusLabel("processing")).toBe("Analyzing crowd flow");
  });
});
