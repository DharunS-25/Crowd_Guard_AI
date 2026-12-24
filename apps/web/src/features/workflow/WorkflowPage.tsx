import { useEffect, useMemo, useState } from "react";
import { createApi, type AnalysisStatusResponse } from "../../api";
import { buildWorkflowSnapshot, workflowHealth, type WorkerRuntime } from "./workflow";

interface WorkflowPageProps {
  analysis: AnalysisStatusResponse | null;
  pollError: string;
  workerNotice?: string;
  refreshing: boolean;
  onRefresh: () => void;
}

const STATE_LABELS = {
  idle: "Not started",
  current: "In progress",
  complete: "Complete",
  waiting: "Waiting for worker",
  stalled: "No recent progress",
  failed: "Failed",
  cancelled: "Cancelled",
} as const;

// The parent supplies the analysis poll and a display-only worker notice.
// Fetch structured capability flags only while the workflow needs them.
function useWorkerHealth(job: string | null) {
  const api = useMemo(() => createApi(), []);
  const [revision, setRevision] = useState(0);
  const [reading, setReading] = useState<{ job: string; value: WorkerRuntime | null }>();
  useEffect(() => {
    if (!job) {
      setReading(undefined);
      return;
    }
    let active = true;
    let timer: number;
    let watchdog: number;
    async function poll() {
      let expired = false;
      const publish = (value: WorkerRuntime | null) => {
        if (!active || expired) return;
        window.clearTimeout(watchdog);
        setReading({ job: job!, value });
        timer = window.setTimeout(poll, 5000);
      };
      watchdog = window.setTimeout(() => {
        publish(null);
        expired = true;
      }, 8000);
      try {
        publish(await api.getRuntime());
      } catch {
        publish(null);
      }
    }
    void poll();
    return () => {
      active = false;
      window.clearTimeout(timer);
      window.clearTimeout(watchdog);
    };
  }, [api, job, revision]);
  return {
    runtime: reading?.job === job ? reading.value : undefined,
    refresh: () => setRevision((n) => n + 1),
  };
}

export function WorkflowPage({ analysis, pollError, refreshing, onRefresh }: WorkflowPageProps) {
  const snapshot = buildWorkflowSnapshot(analysis);
  const active = analysis && ["queued", "validating", "processing"].includes(analysis.status);
  const worker = useWorkerHealth(active ? analysis.analysis_id : null);
  const health = workflowHealth(snapshot, worker.runtime, Boolean(pollError));
  const linked = Boolean(new URLSearchParams(window.location.search).get("analysis"));
  const refresh = () => {
    if (refreshing) return;
    worker.refresh();
    onRefresh();
  };

  return (
    <section className="workflow-page" id="monitor" aria-labelledby="workflow-page-title">
      <div className="workspace-header workflow-page-header">
        <div>
          <p className="eyebrow">WORKFLOW</p>
          <h2 id="workflow-page-title">Video progress</h2>
        </div>
        <div className="workflow-page-actions">
          <a className="button button-primary" href="#workspace">{analysis?.status === "completed" ? "View results" : "Open workspace"}</a>
        </div>
      </div>

      {health && (
        <div className={`workflow-health health-${health.kind}`}>
          <div role="status" aria-atomic="true">
            <strong>{health.title}</strong>
            <p>{health.detail}</p>
          </div>
          <button className="button button-secondary" type="button" onClick={refresh} disabled={refreshing}>
            {refreshing ? "Refreshing…" : "Refresh status"}
          </button>
        </div>
      )}
      {!analysis && linked && !pollError && <p role="status">Loading video status…</p>}
      {!analysis ? !pollError && !linked && (
        <section className="workflow-empty">
          <span className="workflow-empty-icon" aria-hidden="true">↑</span>
          <h3>No active video analysis</h3>
          <p>Choose a video in the workspace. This page will then show its upload, validation, zone mapping, analysis and result stages.</p>
          <a className="button button-primary" href="#workspace">Go to video upload</a>
        </section>
      ) : (
        <>
          <section className="workflow-run-card" aria-label="Current analysis status">
            <div>
              <p className="eyebrow">CURRENT ANALYSIS</p>
              <h3>{analysis.source?.display_name ?? analysis.analysis_id}</h3>
              <p className="muted workflow-run-id">{analysis.analysis_id}</p>
            </div>
            <div className="workflow-run-status">
              <span className={`status-pill status-pill-${analysis.status}`}>{analysis.status.replaceAll("_", " ")}</span>
              <small>
                {snapshot.updatedAt && snapshot.ageMs !== null
                  ? `Last server update ${formatAge(snapshot.ageMs)} ago · ${new Date(snapshot.updatedAt).toLocaleString()}`
                  : "The server has not reported an update time."}
              </small>
            </div>
          </section>

          {analysis.status === "failed" && (
            <div className="inline-error workflow-failure" role="alert">
              <strong>{analysis.error?.code ?? "PROCESSING_FAILED"}</strong>
              <p>{analysis.error?.message ?? "The server could not complete this analysis."}</p>
            </div>
          )}

          <section className="workflow-timeline-card" aria-label="Video processing stages">
            <div className="section-heading">
              <div>
                <p className="eyebrow">UPLOAD → ZONES → RESULTS</p>
                <h2>Processing stages</h2>
              </div>
              {analysis.status === "processing" && (
                <span className="workflow-progress-value">{Math.round((analysis.progress ?? 0) * 100)}%</span>
              )}
            </div>
            {analysis.status === "processing" && (
              <div className="progress-track" aria-label="Analysis progress">
                <div className="progress-fill" style={{ width: `${Math.round((analysis.progress ?? 0) * 100)}%` }} />
              </div>
            )}
            <ol className="workflow-timeline">
              {snapshot.steps.map((step, index) => {
                const current = ["stalled", "waiting", "current"].includes(step.state) && active;
                const state = current && health?.kind !== "stale" && health?.kind !== "running" && health?.kind !== "validating"
                  ? "waiting" : step.state;
                const label = current && state === "waiting" && health?.kind !== "queued"
                  ? (health?.kind === "offline" || health?.kind === "unready" ? "Waiting for worker" : "Last known stage")
                  : STATE_LABELS[state];
                return (
                <li key={step.id} className={`workflow-timeline-step step-${state}`}>
                  <span className="workflow-step-marker" aria-hidden="true">{step.state === "complete" ? "✓" : String(index + 1).padStart(2, "0")}</span>
                  <div className="workflow-step-copy">
                    <div className="workflow-step-heading">
                      <h3>{step.title}</h3>
                      <span className={`workflow-step-state state-${state}`}>{label}</span>
                    </div>
                    <p>{step.description}</p>
                  </div>
                </li>
                );
              })}
            </ol>
          </section>

          {active && <p className="workflow-disclaimer">Refresh checks the current job without starting another analysis.</p>}
        </>
      )}
    </section>
  );
}

function formatAge(milliseconds: number): string {
  const seconds = Math.floor(milliseconds / 1000);
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return remainingMinutes ? `${hours}h ${remainingMinutes}m` : `${hours}h`;
}
