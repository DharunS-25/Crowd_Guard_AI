import { useCallback, useEffect, useState } from "react";

import type { AnalysisStatusResponse, CrowdGuardApi } from "../../api";
import { statusLabel } from "../analysis/state";

const PAGE_SIZE = 20;

interface ReadyVideosPageProps {
  api: CrowdGuardApi;
  onOpen?: (analysis: AnalysisStatusResponse) => void;
  status?: "all" | "ready" | "completed";
  canOpen?: boolean;
  activeId?: string;
}

export function ReadyVideosPage({ api, onOpen, status = "all", canOpen = true, activeId }: ReadyVideosPageProps) {
  const kind = status === "all" ? "" : status === "completed" ? "completed " : "ready ";
  const [videos, setVideos] = useState<AnalysisStatusResponse[]>([]);
  const [offset, setOffset] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");

  const loadPage = useCallback(async (nextOffset: number, append: boolean) => {
    if (append) setLoadingMore(true);
    else setLoading(true);
    setError("");
    try {
      const page = await api.listAnalyses({ status: status === "all" ? undefined : status, limit: PAGE_SIZE, offset: nextOffset });
      setVideos((current) => append ? [...current, ...page] : page);
      setOffset(nextOffset + page.length);
      setHasMore(page.length === PAGE_SIZE);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Videos could not be loaded.");
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [api, status]);

  useEffect(() => {
    void loadPage(0, false);
  }, [loadPage]);

  return (
    <section className="ready-videos-page" id="video-library" aria-labelledby="video-library-title">
      <div className="workspace-header ready-videos-header">
        <div>
          <h1 id="video-library-title">Videos</h1>
          <p className="muted">Continue an analysis or watch a completed video.</p>
        </div>
        <div className="library-filter">
          <label htmlFor="video-status-filter">Show</label>
          <select id="video-status-filter" value={status} onChange={(event) => {
            window.location.hash = event.target.value === "ready" ? "#ready-videos" : event.target.value === "completed" ? "#processed-videos" : "#videos";
          }}>
            <option value="all">All videos</option>
            <option value="completed">Completed</option>
            <option value="ready">Ready for zones</option>
          </select>
        </div>
      </div>

      {!canOpen && <p className="status-note">Finish the current upload or action in Analyze before opening another analysis.</p>}
      {error && (
        <div className="inline-error ready-videos-error" role="alert">
          <p>{error}</p>
          <button className="button button-secondary" type="button" onClick={() => void loadPage(0, false)}>Try again</button>
        </div>
      )}

      {loading && videos.length === 0 ? (
        <div className="ready-videos-loading" role="status">Loading {kind}videos…</div>
      ) : videos.length === 0 && !error ? (
        <section className="ready-videos-empty">
          <span className="workflow-empty-icon" aria-hidden="true">✓</span>
          <h3>No {kind}videos yet</h3>
          <p>{status === "completed" ? "Completed analyses will appear here." : status === "ready" ? "Videos will appear here after validation." : "Upload a video to begin."}</p>
          <a className="button button-primary" href="#workspace">Go to video upload</a>
        </section>
      ) : (
        <>
          <div className="ready-video-list" aria-live="polite" aria-busy={loading || loadingMore}>
            {videos.map((video) => (
              <article className="ready-video-card" key={video.analysis_id}>
                <div className="ready-video-icon" aria-hidden="true">▶</div>
                <div className="ready-video-copy">
                  <h3>{video.source?.display_name ?? video.analysis_id}</h3>
                  <p className="ready-video-meta">{sourceSummary(video.source)} · {video.status === "completed" ? `Completed ${formatDate(video.updated_at)}` : `Added ${formatDate(video.created_at)}`}</p>
                </div>
                <div className="ready-video-actions">
                  <span className={`library-status status-${video.status}`}>{statusLabel(video.status)}</span>
                  {video.status === "completed" ? (
                    <a className="button button-primary" href={`#processed-videos/${encodeURIComponent(video.analysis_id)}`}>Watch video</a>
                  ) : (
                    video.status === "awaiting_upload" && video.analysis_id !== activeId ? null :
                    <button className="button button-secondary" type="button"
                      disabled={!canOpen && video.analysis_id !== activeId} onClick={() => onOpen?.(video)}>
                      {video.status === "ready" ? "Set zones" : video.status === "awaiting_upload" ? "Continue upload" : "View status"}
                    </button>
                  )}
                </div>
              </article>
            ))}
          </div>
          {hasMore && (
            <div className="ready-videos-more">
              <button className="button button-secondary" type="button" disabled={loadingMore} onClick={() => void loadPage(offset, true)}>
                {loadingMore ? "Loading…" : "Load more videos"}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function sourceSummary(source: AnalysisStatusResponse["source"]): string {
  if (!source) return "Video details unavailable";
  const details: string[] = [];
  if (source.duration_s != null) details.push(formatDuration(source.duration_s));
  if (source.width && source.height) details.push(`${source.width} × ${source.height}`);
  if (source.size_bytes != null) details.push(formatBytes(source.size_bytes));
  return details.length ? details.join(" · ") : "Video details unavailable";
}

function formatDuration(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function formatDate(value: string): string {
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? new Date(timestamp).toLocaleDateString() : "date unavailable";
}
