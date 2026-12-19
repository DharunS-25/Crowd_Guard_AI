import { describe, expect, it } from "vitest";

import type { AnalysisStatusResponse } from "../../api";
import { buildWorkflowSnapshot } from "./workflow";

const NOW = Date.parse("2026-11-29T15:00:00.000Z");

function analysis(status: AnalysisStatusResponse["status"], updatedAt: string, stage: AnalysisStatusResponse["stage"] = null): AnalysisStatusResponse {
  return {
    analysis_id: "an-test",
    status,
    stage,
    progress: 0,
    created_at: "2026-11-29T14:55:00.000Z",
    updated_at: updatedAt,
  };
}

describe("workflow monitor snapshot", () => {
  it("shows an upload as complete once server validation has started", () => {
    const snapshot = buildWorkflowSnapshot(analysis("validating", "2026-11-29T14:59:30.000Z", "download"), NOW);

    expect(snapshot.steps.find((step) => step.id === "upload")?.state).toBe("complete");
    expect(snapshot.steps.find((step) => step.id === "validation")?.state).toBe("current");
    expect(snapshot.stalled).toBe(false);
  });

  it("flags validation with no server status update as stalled and explains the likely worker wait", () => {
    const snapshot = buildWorkflowSnapshot(analysis("validating", "2026-11-29T14:55:00.000Z", "download"), NOW);

    expect(snapshot.stalled).toBe(true);
    expect(snapshot.steps.find((step) => step.id === "validation")?.state).toBe("stalled");
    expect(snapshot.stallMessage).toMatch(/background worker/i);
  });

  it("distinguishes a fresh queued job from a stalled queue", () => {
    const fresh = buildWorkflowSnapshot(analysis("queued", "2026-11-29T14:59:30.000Z"), NOW);
    const stale = buildWorkflowSnapshot(analysis("queued", "2026-11-29T14:55:00.000Z"), NOW);

    expect(fresh.steps.find((step) => step.id === "analysis")?.state).toBe("waiting");
    expect(fresh.stalled).toBe(false);
    expect(stale.steps.find((step) => step.id === "analysis")?.state).toBe("stalled");
    expect(stale.stallMessage).toMatch(/queued/i);
  });

  it("shows the upload step as current when no analysis has been created", () => {
    const snapshot = buildWorkflowSnapshot(null, NOW);

    expect(snapshot.steps.find((step) => step.id === "upload")?.state).toBe("current");
    expect(snapshot.steps.filter((step) => step.state === "complete")).toHaveLength(0);
    expect(snapshot.updatedAt).toBeNull();
  });

  it("reports an encoding stall without marking completed validation as stalled", () => {
    const snapshot = buildWorkflowSnapshot(analysis("processing", "2026-11-29T14:55:00.000Z", "encode"), NOW);
    expect(snapshot.steps.find((step) => step.id === "analysis")?.state).toBe("stalled");
    expect(snapshot.steps.find((step) => step.id === "validation")?.state).toBe("complete");
    expect(snapshot.stallMessage).toMatch(/no analysis progress/i);
  });
});
