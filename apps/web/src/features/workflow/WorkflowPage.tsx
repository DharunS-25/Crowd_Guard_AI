import type { AnalysisStatusResponse } from "../../api";
import { buildWorkflowSnapshot } from "./workflow";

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

export function WorkflowPage({ analysis, pollError, workerNotice, refreshing, onRefresh }: WorkflowPageProps) {
  const snapshot = buildWorkflowSnapshot(analysis);

  return (
    <section className="workflow-page" id="monitor" aria-labelledby="workflow-page-title">
      <div className="workspace-header workflow-page-header">
        <div>
          <p className="eyebrow">LIVE WORKFLOW</p>
          <h2 id="workflow-page-title">See where the video is</h2>
          <p className="muted">Each step reflects the latest analysis status reported by the server.</p>
        </div>
        <div className="workflow-page-actions">
          <button className="button button-secondary" type="button" onClick={onRefresh} disabled={!analysis || refreshing}>
            {refreshing ? "Refreshing…" : "Refresh status"}
          </button>
          <a className="button button-primary" href="#workspace">Open workspace</a>
        </div>
      </div>

      {!analysis ? (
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
                {snapshot.updatedAt
                  ? `Last server update ${snapshot.ageMs === null ? "" : `${formatAge(snapshot.ageMs)} ago`} · ${new Date(snapshot.updatedAt).toLocaleString()}`
                  : "The server has not reported an update time."}
              </small>
            </div>
          </section>

          {workerNotice && <p className="muted" role="status">{workerNotice}</p>}
          {snapshot.stallMessage && (
            <div className="workflow-stall-alert" role="alert">
              <strong>Processing appears stalled</strong>
              <p>{workerNotice?.startsWith('Worker online')
                ? 'The worker is online, but this job has no recent progress update. It may be waiting on storage or a slow processing stage.'
                : snapshot.stallMessage}</p>
              <p>Upload has been accepted. Check that the CrowdGuard worker is running, can reach the job database and can read the private S3 object, then refresh this status.</p>
            </div>
          )}

          {pollError && <p className="inline-error" role="status">Status connection interrupted: {pollError}. Automatic retry is active.</p>}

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
              {snapshot.steps.map((step, index) => (
                <li key={step.id} className={`workflow-timeline-step step-${step.state}`}>
                  <span className="workflow-step-marker" aria-hidden="true">{step.state === "complete" ? "✓" : String(index + 1).padStart(2, "0")}</span>
                  <div className="workflow-step-copy">
                    <div className="workflow-step-heading">
                      <h3>{step.title}</h3>
                      <span className={`workflow-step-state state-${step.state}`}>{STATE_LABELS[step.state]}</span>
                    </div>
                    <p>{step.description}</p>
                  </div>
                </li>
              ))}
            </ol>
          </section>

          <p className="workflow-disclaimer">
            Worker availability uses a separate heartbeat. Stage progress reflects the latest analysis update; an online worker can still be waiting on storage or processing a slow stage.
          </p>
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
