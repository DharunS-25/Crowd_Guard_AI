import type { AnalysisStatusResponse } from "../../api";

export type AnalysisStatus = AnalysisStatusResponse["status"];

const TERMINAL_STATUSES = new Set<AnalysisStatus>(["completed", "failed", "cancelled"]);

export function isTerminalStatus(status: AnalysisStatus): boolean {
  return TERMINAL_STATUSES.has(status);
}

export function shouldPoll(status: AnalysisStatus): boolean {
  return status === "awaiting_upload" || status === "validating" || status === "queued" || status === "processing";
}

export function statusLabel(status: AnalysisStatus): string {
  const labels: Record<AnalysisStatus, string> = {
    awaiting_upload: "Waiting for upload",
    validating: "Checking video",
    ready: "Ready for zones",
    queued: "In queue",
    processing: "Analyzing crowd flow",
    completed: "Analysis complete",
    failed: "Analysis failed",
    cancelled: "Analysis cancelled",
  };
  return labels[status];
}
