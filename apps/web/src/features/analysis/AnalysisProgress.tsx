import type { AnalysisStatusResponse } from "../../api";
import { statusLabel } from "./state";

interface AnalysisProgressProps {
  analysis: AnalysisStatusResponse | null;
  cancelling?: boolean;
  onCancel?: () => void;
  onNewAnalysis?: () => void;
}

export function AnalysisProgress({ analysis, onCancel, onNewAnalysis, cancelling }: AnalysisProgressProps) {
  if (!analysis) return null;

  const progressPercent = Math.round((analysis.progress ?? 0) * 100);
  const canCancel = analysis.status === "queued" || analysis.status === "processing";
  const terminal = analysis.status === "failed" || analysis.status === "cancelled";

  return (
    <section className={`analysis-card status-${analysis.status}`} aria-labelledby="analysis-status-heading">
      <div className="section-heading">
        <div>
          <h2 id="analysis-status-heading">{statusLabel(analysis.status)}</h2>
        </div>
      </div>
      {analysis.source && <p className="muted source-name">{analysis.source.display_name} · {formatDuration(analysis.source.duration_s)} · {formatDimensions(analysis.source.width, analysis.source.height)}</p>}
      {analysis.status === "processing" && (
        <progress value={progressPercent} max={100} aria-label="Analysis progress" />
      )}
      <p className="stage-copy">
        {analysis.status === "processing" && analysis.stage ? `Current stage: ${humanizeStage(analysis.stage)} · ${progressPercent}%` : stageDescription(analysis.status)}
      </p>
      {analysis.status === "failed" && (
        <div className="inline-error" role="alert">
          <strong>{analysis.error?.code ?? "PROCESSING_FAILED"}</strong>
          <p>{analysis.error?.message ?? "This video could not be analyzed. Upload a new video and try again."}</p>
        </div>
      )}
      {analysis.status === "cancelled" && <p className="status-note">Processing was cancelled. No partial result is available.</p>}
      {canCancel && onCancel && <button type="button" className="button button-quiet" disabled={cancelling} onClick={onCancel}>{cancelling ? "Cancelling..." : "Cancel analysis"}</button>}
      {terminal && onNewAnalysis && <button type="button" className="button button-secondary" onClick={onNewAnalysis}>Start another analysis</button>}
    </section>
  );
}

function stageDescription(status: AnalysisStatusResponse["status"]): string {
  const descriptions: Record<AnalysisStatusResponse["status"], string> = {
    awaiting_upload: "Waiting for the video upload to finish.",
    validating: "Checking the video format, duration and frames, then extracting a preview.",
    ready: "Video is ready. Draw the venue zones on the preview frame to continue.",
    queued: "The video is queued for processing.",
    processing: "Crowd features and zone assessments are being prepared.",
    completed: "The annotated video and machine-readable results are ready.",
    failed: "The analysis could not be completed.",
    cancelled: "The analysis was cancelled.",
  };
  return descriptions[status];
}

function humanizeStage(stage: NonNullable<AnalysisStatusResponse["stage"]>): string {
  return stage.replaceAll("_", " ").replace(/\b\w/g, (letter: string) => letter.toUpperCase());
}

function formatDuration(seconds?: number | null): string {
  if (seconds == null) return "Duration unavailable";
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")} duration`;
}

function formatDimensions(width?: number | null, height?: number | null): string {
  return width && height ? `${width} × ${height}` : "Resolution unavailable";
}
