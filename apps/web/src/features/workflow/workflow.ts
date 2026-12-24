import type { AnalysisStatusResponse, CrowdGuardApi } from "../../api";

export type WorkflowStepState = "idle" | "current" | "complete" | "waiting" | "stalled" | "failed" | "cancelled";

export interface WorkflowStep {
  id: "upload" | "validation" | "zones" | "analysis" | "results";
  title: string;
  description: string;
  state: WorkflowStepState;
}

export interface WorkflowSnapshot {
  status: AnalysisStatusResponse["status"] | undefined;
  steps: WorkflowStep[];
  updatedAt: string | null;
  ageMs: number | null;
  stalled: boolean;
  stallMessage: string | null;
}

const STALE_AFTER_MS = 5 * 60_000;
const WORKER_WAIT_STATUSES = new Set<AnalysisStatusResponse["status"]>(["validating", "queued", "processing"]);

export function buildWorkflowSnapshot(
  analysis: AnalysisStatusResponse | null,
  now = Date.now(),
  staleAfterMs = STALE_AFTER_MS,
): WorkflowSnapshot {
  const updatedAt = analysis?.updated_at ?? null;
  const updatedTime = updatedAt ? Date.parse(updatedAt) : Number.NaN;
  const ageMs = Number.isFinite(updatedTime) ? Math.max(0, now - updatedTime) : null;
  const stalled = Boolean(
    analysis &&
    WORKER_WAIT_STATUSES.has(analysis.status) &&
    ageMs !== null &&
    ageMs >= staleAfterMs,
  );
  const elapsed = ageMs === null ? "" : formatElapsed(ageMs);

  let stallMessage: string | null = null;
  if (stalled && analysis) {
    stallMessage = analysis.status === "processing"
      ? `The server has reported no analysis progress for ${elapsed}.`
      : analysis.status === "validating"
      ? `The server has reported no validation progress for ${elapsed}.`
      : `The last update showed this job queued ${elapsed} ago.`;
  }

  return {
    status: analysis?.status,
    steps: makeSteps(analysis, stalled),
    updatedAt,
    ageMs,
    stalled,
    stallMessage,
  };
}

export type WorkerRuntime = Awaited<ReturnType<CrowdGuardApi["getRuntime"]>>;

export function workflowHealth(snapshot: WorkflowSnapshot, runtime: WorkerRuntime | null | undefined, disconnected: boolean) {
  const { status, ageMs, stalled, stallMessage } = snapshot;
  if (disconnected) return {
    kind: "connection", title: "Status connection interrupted",
    detail: "CrowdGuard is reconnecting. Any progress shown is the last saved update.",
  } as const;
  if (!status || !WORKER_WAIT_STATUSES.has(status)) return null;
  if (runtime === undefined) return {
    kind: "checking", title: "Checking worker status", detail: "Waiting for the latest heartbeat.",
  } as const;
  if (!runtime || typeof runtime.online !== "boolean") return {
    kind: "unavailable", title: "Worker status unavailable",
    detail: "The API did not return worker health. CrowdGuard will retry automatically.",
  } as const;
  if (!runtime.online) return {
    kind: "offline", title: "Worker offline",
    detail: "No recent worker heartbeat. Ask the operator to start a CrowdGuard worker. Your existing job can be picked up when a worker returns.",
  } as const;
  const validation = status === "validating";
  if (!(validation ? runtime.validation_ready : runtime.analysis_ready)) return {
    kind: "unready", title: validation ? "Waiting for a validation worker" : "Waiting for an analysis worker",
    detail: "A worker is online but none reports readiness for this stage. Ask the operator to check worker setup.",
  } as const;
  if (status === "queued") return {
    kind: "queued", title: "Waiting in queue",
    detail: (stalled ? stallMessage + " " : "") + "An analysis worker is online. The job is waiting to be claimed.",
  } as const;
  if (ageMs === null) return {
    kind: "unknown", title: "Progress time unavailable",
    detail: "A worker is online. The last update time could not be verified.",
  } as const;
  if (stalled) return {
    kind: "stale", title: "No recent progress",
    detail: `A worker is online. ${stallMessage} Ask the operator to check this job if the stage stays unchanged.`,
  } as const;
  return validation
    ? { kind: "validating", title: "Preparing video", detail: "A validation worker is online. The preview will appear in the workspace when ready." } as const
    : { kind: "running", title: "Analysis running", detail: "An analysis worker is online. Progress updates automatically." } as const;
}

function makeSteps(analysis: AnalysisStatusResponse | null, stalled: boolean): WorkflowStep[] {
  const status = analysis?.status;
  const hasUpload = Boolean(status && status !== "awaiting_upload");
  const validationComplete = Boolean(status && ["ready", "queued", "processing", "completed"].includes(status));
  const analysisStarted = Boolean(status && ["queued", "processing", "completed"].includes(status));
  const isTerminalFailure = status === "failed" || status === "cancelled";

  const validationFailed = status === "failed" && (analysis?.stage === "download" || analysis?.stage === "probe");
  const analysisFailed = status === "failed" && !validationFailed;

  return [
    {
      id: "upload",
      title: "Upload video to private storage",
      description: !status || status === "awaiting_upload"
        ? "The browser sends the video in resumable parts directly to S3."
        : "The upload was accepted and the server created an analysis record.",
      state: hasUpload ? "complete" : "current",
    },
    {
      id: "validation",
      title: "Validate and prepare video",
      description: status === "validating"
        ? `Worker stage: ${humanize(analysis?.stage ?? "download")}. The server checks the media and prepares a preview.`
        : "The worker retrieves the object, validates its format and decodes frames for a preview.",
      state: validationFailed
        ? "failed"
        : validationComplete
          ? "complete"
          : status === "validating"
            ? stalled ? "stalled" : "current"
            : "idle",
    },
    {
      id: "zones",
      title: "Map venue zones",
      description: "Draw and save the polygon zones that should receive separate assessments.",
      state: status === "ready"
        ? "current"
        : analysisStarted
          ? "complete"
          : isTerminalFailure
            ? "idle"
            : "idle",
    },
    {
      id: "analysis",
      title: "Detect, track and assess crowd risk",
      description: status === "processing" && analysis?.stage
        ? `Current model pipeline stage: ${humanize(analysis.stage)}.`
        : status === "queued"
          ? "The analysis job is waiting for a worker to claim it."
          : "The worker extracts temporal features and applies the configured zone risk policy.",
      state: analysisFailed
        ? "failed"
        : status === "cancelled"
          ? "cancelled"
          : status === "completed"
            ? "complete"
            : status === "processing"
              ? stalled ? "stalled" : "current"
              : status === "queued"
                ? stalled ? "stalled" : "waiting"
                : "idle",
    },
    {
      id: "results",
      title: "Review overlay and results",
      description: "Inspect zone assessments, the annotated video and downloadable result files.",
      state: status === "completed" ? "complete" : "idle",
    },
  ];
}

export function formatElapsed(milliseconds: number): string {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  if (seconds < 60) return `${seconds} second${seconds === 1 ? "" : "s"}`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"}`;
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return remainingMinutes
    ? `${hours}h ${remainingMinutes}m`
    : `${hours} hour${hours === 1 ? "" : "s"}`;
}

function humanize(value: string): string {
  return value.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}
