import { describe, expect, it } from "vitest";

import type { AnalysisStatusResponse } from "../../api";
import { buildWorkflowSnapshot, workflowHealth } from "./workflow";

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
    expect(snapshot.stallMessage).toMatch(/validation progress/i);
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

describe("workflow health", () => {
  const online = { online: true, validation_ready: true, analysis_ready: true };
  const offline = { online: false, validation_ready: false, analysis_ready: false };
  const old = "2026-11-29T14:52:00Z";
  const fresh = "2026-11-29T14:59:56Z";
  const read = (status: AnalysisStatusResponse["status"], time = fresh) =>
    buildWorkflowSnapshot(analysis(status, time), NOW);

  it("keeps a queue wait distinct from missing progress", () => {
    expect(workflowHealth(read("queued", old), online, false)?.kind).toBe("queued");
    expect(workflowHealth(read("processing", old), online, false)?.kind).toBe("stale");
    expect(workflowHealth(read("processing"), online, false)?.kind).toBe("running");
    expect(workflowHealth(read("validating"), online, false)?.kind).toBe("validating");
  });

  it("uses the capability for the current phase", () => {
    const validationOnly = { ...online, analysis_ready: false };
    expect(workflowHealth(read("validating"), validationOnly, false)?.kind).toBe("validating");
    expect(workflowHealth(read("queued"), validationOnly, false)?.kind).toBe("unready");
    expect(workflowHealth(read("validating"), { ...online, validation_ready: false }, false)?.kind).toBe("unready");
  });

  it("prioritizes API failures over a cached offline or stale diagnosis", () => {
    expect(workflowHealth(read("processing", old), offline, true)?.kind).toBe("connection");
    expect(workflowHealth(read("validating", old), null, false)?.kind).toBe("unavailable");
    expect(workflowHealth(read("validating", old), undefined, false)?.kind).toBe("checking");
    expect(workflowHealth(read("processing"), offline, false)?.kind).toBe("offline");
  });

  it("clears worker notices for finished and non-worker phases", () => {
    for (const status of ["ready", "failed", "cancelled", "completed", "awaiting_upload"] as const) {
      expect(workflowHealth(read(status, old), offline, false)).toBeNull();
    }
  });

  it("does not call an invalid timestamp fresh or assert that storage failed", () => {
    const snapshot = read("validating", "invalid");
    expect(workflowHealth(snapshot, online, false)?.kind).toBe("unknown");
    expect(read("validating", old).stallMessage).not.toMatch(/storage|s3|retrieve/i);
  });
});
