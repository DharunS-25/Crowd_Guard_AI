import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { createApi, type AnalysisStatusResponse, type PreviewFrameLink } from "./api";
import { AnalysisProgress } from "./features/analysis/AnalysisProgress";
import { shouldPoll, statusLabel } from "./features/analysis/state";
import { ResultsPanel } from "./features/results/ResultsPanel";
import { ReadyVideosPage } from "./features/ready/ReadyVideosPage";
import { UploadPanel } from "./features/upload/UploadPanel";
import { readUploadRef, type KeyValueStorage, type UploadSessionRef } from "./features/upload/upload";
import { LivePage } from "./features/workflow/LivePage";
import { WorkflowPage } from "./features/workflow/WorkflowPage";
import { buildWorkflowSnapshot } from "./features/workflow/workflow";
import { ZoneEditor, type ZonePolygon } from "./features/zones/ZoneEditor";
import { CameraQualityNotice } from "./features/zones/CameraQualityNotice";
import { cameraMapIssue, currentCameraReference, latestCameraMaps } from "./features/zones/cameraZones";

const ACTIVE_ANALYSIS_KEY = "crowdguard:active-analysis";

export function App() {
  const api = useMemo(() => createApi(), []);
  const storage = useMemo(browserStorage, []);
  const main = useRef<HTMLElement>(null);
  const [hash, setHash] = useState(window.location.hash);
  const page = pageFromHash(hash);
  const replayId = /^#processed-videos\/(an_[a-zA-Z0-9_-]{1,64})$/.exec(hash)?.[1];
  const [analysisId, setAnalysisId] = useState(() => {
    const linked = new URLSearchParams(window.location.search).get("analysis");
    return linked && /^an_[a-zA-Z0-9_-]{1,64}$/.test(linked) ? linked : storage.getItem(ACTIVE_ANALYSIS_KEY) ?? "";
  });
  const [analysis, setAnalysis] = useState<AnalysisStatusResponse | null>(null);
  const [uploadKey, setUploadKey] = useState(0);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [preview, setPreview] = useState<PreviewFrameLink | null>(null);
  const activeId = useRef(analysisId);
  activeId.current = analysisId;
  const previewUrl = preview?.analysis_id === analysisId ? preview.url : "";
  const [zones, setZones] = useState<ZonePolygon[]>([]);
  const [cameraMaps, setCameraMaps] = useState<ReturnType<typeof latestCameraMaps>>();
  const [cameraMapsError, setCameraMapsError] = useState(false);
  const [cameraMapsAttempt, setCameraMapsAttempt] = useState(0);
  const [cameraId, setCameraId] = useState("");
  const [saveCameraMap, setSaveCameraMap] = useState(false);
  const [reviewingCameraMap, setReviewingCameraMap] = useState(false);
  const [usingCameraMap, setUsingCameraMap] = useState(false);
  const [pendingZoneEdits, setPendingZoneEdits] = useState(false);
  const [startBusy, setStartBusy] = useState(false);
  const [cancelBusy, setCancelBusy] = useState(false);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [previewError, setPreviewError] = useState("");
  const [pollError, setPollError] = useState("");
  const [startMessage, setStartMessage] = useState("");
  const [workerNotice, setWorkerNotice] = useState("");
  const status = analysis?.status;
  const quality = preview?.analysis_id === analysisId ? preview.camera_quality : null;
  const selectedMap = cameraMaps?.get(cameraId);
  const cameraIssue = cameraMapIssue(quality, selectedMap);
  const validCameraId = /^[A-Za-z0-9_-]{1,64}$/.test(cameraId);
  const reviewMap = reviewingCameraMap && !cameraIssue ? selectedMap : undefined;
  const cannotStart = !zones.length || pendingZoneEdits || startBusy || reviewingCameraMap ||
    (usingCameraMap && Boolean(cameraIssue)) ||
    (saveCameraMap && (!cameraMaps || !validCameraId || Boolean(cameraIssue)));

  useEffect(() => {
    const url = new URL(window.location.href);
    if (analysisId) {
      url.searchParams.set("analysis", analysisId);
      storage.setItem(ACTIVE_ANALYSIS_KEY, analysisId);
    } else {
      url.searchParams.delete("analysis");
      storage.removeItem(ACTIVE_ANALYSIS_KEY);
    }
    window.history.replaceState(null, "", url);
  }, [analysisId, storage]);

  useEffect(() => {
    const sync = () => {
      setHash(window.location.hash);
      window.scrollTo(0, 0);
      main.current?.focus({ preventScroll: true });
    };
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        const runtime = await api.getRuntime();
        if (!active) return;
        setWorkerNotice(!runtime.online ? "Worker offline. Videos will wait until a worker starts."
          : runtime.analysis_ready ? "" : "The worker is starting. Crowd analysis may have to wait.");
      } catch {
        if (active) setWorkerNotice("Worker status unavailable. Check the API connection.");
      }
      if (active) timer = window.setTimeout(refresh, 5000);
    };
    void refresh();
    return () => { active = false; window.clearTimeout(timer); };
  }, [api]);

  useEffect(() => {
    if (!analysisId) return;
    let active = true;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const next = await api.getAnalysis(analysisId);
        if (!active) return;
        setAnalysis(next);
        setPollError("");
        if (shouldPoll(next.status)) timer = window.setTimeout(poll, 1800);
      } catch (error) {
        if (!active) return;
        setPollError(error instanceof Error ? error.message : "Status could not be refreshed.");
        timer = window.setTimeout(poll, 5000);
      }
    };
    void poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [api, analysisId, status]);

  useEffect(() => {
    if (!analysisId || status !== "ready") {
      setPreview(null);
      return;
    }
    let active = true;
    setPreviewError("");
    void api.getPreviewFrame(analysisId).then(link => {
      if (active) setPreview(link);
    }).catch(() => {
      if (active) setPreviewError("The preview frame could not be loaded.");
    });
    return () => { active = false; };
  }, [api, analysisId, status]);

  useEffect(() => {
    if (!analysisId || status !== "ready") return;
    let active = true;
    setCameraMapsError(false);
    const fetchMaps = async () => {
      const maps = [];
      const limit = 200;
      for (let offset = 0; active; offset += limit) {
        const page = await api.listZoneConfigs({ limit, offset });
        maps.push(...page);
        if (page.length < limit) break;
      }
      if (active) setCameraMaps(latestCameraMaps(maps));
    };
    void fetchMaps().catch(() => {
      if (active) setCameraMapsError(true);
    });
    return () => { active = false; };
  }, [api, analysisId, status, cameraMapsAttempt]);

  const selectAnalysis = (id: string, selected: AnalysisStatusResponse | null = null) => {
    setAnalysisId(id);
    setAnalysis(selected);
    setZones([]);
    setCameraMaps(undefined);
    setCameraMapsError(false);
    setCameraId("");
    setSaveCameraMap(false);
    setReviewingCameraMap(false);
    setUsingCameraMap(false);
    setPendingZoneEdits(false);
    setPreview(null);
    setPreviewError("");
    setActionError("");
    setPollError("");
  };

  const refreshPreview = useCallback(async () => {
    try {
      const link = await api.getPreviewFrame(analysisId);
      if (analysisId !== activeId.current) return;
      setPreview(link);
      setPreviewError("");
    } catch {
      if (analysisId === activeId.current) setPreviewError("A fresh preview link could not be created.");
    }
  }, [api, analysisId]);

  const startAnalysis = async () => {
    if (!analysisId || cannotStart) return;
    setStartBusy(true);
    setActionError("");
    setStartMessage("Saving your zone map...");
    try {
      const config = await api.createZoneConfig({
        name: `Venue zones - ${new Date().toLocaleDateString()}`, camera_id: validCameraId ? cameraId : "cam-1", zones,
        ...(saveCameraMap ? { camera_reference: currentCameraReference(quality) } : {}),
      });
      setStartMessage("Queueing the analysis...");
      setAnalysis(await api.startAnalysis(analysisId, config.id));
      main.current?.focus();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "The analysis could not be started.");
    } finally {
      setStartMessage("");
      setStartBusy(false);
    }
  };

  const cancelAnalysis = async () => {
    if (!analysisId || cancelBusy) return;
    setCancelBusy(true);
    setActionError("");
    try {
      setAnalysis(await api.cancelAnalysis(analysisId));
      main.current?.focus();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "The analysis could not be cancelled.");
    } finally {
      setCancelBusy(false);
    }
  };

  const refreshStatus = async () => {
    if (!analysisId || refreshBusy) return;
    setRefreshBusy(true);
    try {
      setAnalysis(await api.getAnalysis(analysisId));
      setPollError("");
    } catch (error) {
      setPollError(error instanceof Error ? error.message : "Status could not be refreshed.");
    } finally {
      setRefreshBusy(false);
    }
  };

  const savedUpload = readUploadRef(storage);
  const canSwitch = !uploadBusy && !startBusy && !cancelBusy && !refreshBusy && !savedUpload;
  const confirmSwitch = () => !(status === "ready" && (pendingZoneEdits || zones.length || reviewingCameraMap)) ||
    window.confirm("Leave this video? Unsaved zone settings will be discarded. You can reopen the video from Videos.");

  const newAnalysis = () => {
    if (!canSwitch || !confirmSwitch()) return;
    selectAnalysis("");
    setUploadKey((value) => value + 1);
    main.current?.focus();
  };

  const step = status === "ready" ? 1 : status === "queued" || status === "processing" || status === "completed" ? 2 : 0;
  const activeJob = status === "queued" || status === "processing";
  const showUpload = !status || status === "awaiting_upload" || Boolean(savedUpload?.analysis_id === analysisId && savedUpload);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#dashboard-content" onClick={(event) => {
        event.preventDefault();
        main.current?.focus();
      }}>Skip to content</a>
      <header className="topbar">
        <a className="brand" href="#workspace" aria-label="CrowdGuard home">
          <span className="brand-mark" aria-hidden="true"><span /></span>
          <strong>CrowdGuard</strong>
        </a>
        <nav aria-label="Primary navigation">
          <a aria-current={page === "workspace" || page === "monitor" ? "page" : undefined} href="#workspace">Analyze</a>
          <a aria-current={page === "ready" || page === "processed" || page === "videos" ? "page" : undefined} href="#videos">Videos</a>
          <a aria-current={page === "live" ? "page" : undefined} href="#live">Live</a>
        </nav>
      </header>

      <main id="dashboard-content" tabIndex={-1} ref={main}>
        <LivePage api={api} workerNotice={workerNotice} active={page === "live"}
          analyzing={activeJob && (page === "workspace" || page === "monitor")} />
        {page === "monitor" && <WorkflowPage analysis={analysis} pollError={pollError} workerNotice={workerNotice}
          refreshing={refreshBusy} onRefresh={() => void refreshStatus()} />}
        {(page === "ready" || page === "processed" || page === "videos") && (replayId ? (
          <section className="processed-replay" aria-label="Processed video playback">
            <a className="dashboard-link" href="#videos">Back to videos</a>
            <ResultsPanel key={replayId} api={api} analysisId={replayId} replay />
          </section>
        ) : <ReadyVideosPage key={page} api={api} status={page === "ready" ? "ready" : page === "processed" ? "completed" : "all"}
          canOpen={canSwitch} activeId={analysisId} onOpen={(video) => {
          if (video.analysis_id !== analysisId) {
            if (!canSwitch || !confirmSwitch()) return;
            selectAnalysis(video.analysis_id, video);
          }
          window.location.hash = "#workspace";
        }} />)}

        <section className="analysis-workspace" hidden={page !== "workspace"} aria-labelledby="workspace-title">
          <div className="dashboard-heading">
            <div>
              <h1 id="workspace-title">Analyze a video</h1>
              <ol className="dashboard-steps" aria-label="Analysis steps">
                {["Upload", "Set zones", "Review"].map((label, index) => (
                  <li key={label} aria-current={index === step ? "step" : undefined}>{label}</li>
                ))}
              </ol>
            </div>
            {canSwitch && (status === "completed" || activeJob || status === "validating" || status === "ready" || (pollError && !analysis)) &&
              <button className="button button-secondary" type="button" onClick={newAnalysis}>New video</button>}
          </div>

          <div className="visually-hidden" role="status">{status ? statusLabel(status) : ""}</div>
          <div className="primary-column">
            {workerNotice && (!status || status === "validating" || status === "queued") &&
              <p className="status-note" role="status">{workerNotice}</p>}
            <div hidden={!showUpload}>
              <UploadPanel key={uploadKey} api={api} storage={storage}
                onBusyChange={setUploadBusy}
                onSession={(reference: UploadSessionRef) => selectAnalysis(reference.analysis_id)}
                onUploaded={(id) => { selectAnalysis(id); if (pageFromHash(window.location.hash) === "workspace") main.current?.focus(); }} />
            </div>
            {analysis && status !== "completed" && status !== "ready" && status !== "awaiting_upload" &&
              <AnalysisProgress analysis={analysis} onCancel={activeJob ? cancelAnalysis : undefined} cancelling={cancelBusy}
                onNewAnalysis={canSwitch && (status === "failed" || status === "cancelled") ? newAnalysis : undefined} />}
            {buildWorkflowSnapshot(analysis).stalled &&
              <p className="status-note" role="status">Processing appears stalled. <a className="dashboard-link" href="#monitor">View processing details</a></p>}
            {pollError && <p className="inline-error" role="status">Status connection interrupted. Retrying...</p>}
            {status === "ready" && (
              <>
                <p className="source-name">{analysis?.source?.display_name}</p>
                {previewUrl ? (
                  <>
                    <CameraQualityNotice quality={quality} />
                    <section className="camera-setup" aria-label="Saved camera maps">
                      <h2>Saved camera maps</h2>
                      {cameraMapsError ? <p role="status">Saved camera maps could not be loaded.{" "}
                        <button type="button" className="button button-secondary" onClick={() => setCameraMapsAttempt(n => n + 1)}>Retry saved maps</button>
                      </p> : !cameraMaps ? <p role="status">Loading saved camera maps…</p> : <>
                        <div className="camera-options">
                          {!!cameraMaps.size && <label>Registered camera
                            <select value={selectedMap ? cameraId : ""} disabled={usingCameraMap || startBusy} onChange={event => {
                              setCameraId(event.target.value);
                              setReviewingCameraMap(false);
                              setSaveCameraMap(false);
                            }}>
                              <option value="">Select a camera</option>
                              {[...cameraMaps.keys()].sort().map(id => <option key={id} value={id}>{id}</option>)}
                            </select>
                          </label>}
                          <label>Camera ID for this recording
                            <input value={cameraId} maxLength={64} disabled={usingCameraMap || startBusy} onChange={event => {
                              setCameraId(event.target.value);
                              setReviewingCameraMap(false);
                              setSaveCameraMap(false);
                            }} />
                          </label>
                          {selectedMap && !usingCameraMap && !reviewingCameraMap && !cameraIssue && <button type="button"
                            className="button button-secondary" disabled={Boolean(zones.length || pendingZoneEdits || startBusy)}
                            onClick={() => setReviewingCameraMap(true)}>Review saved zones</button>}
                        </div>
                        {cameraId && !validCameraId && <p role="status">Use letters, numbers, dashes or underscores for the camera ID.</p>}
                        {cameraIssue && <p role="status">{cameraIssue}</p>}
                        {!cameraIssue && selectedMap && !usingCameraMap && !reviewingCameraMap && Boolean(zones.length || pendingZoneEdits) &&
                          <p>Clear your current zones and draft to review the saved map.</p>}
                        {usingCameraMap && <p role="status">Reviewed zones applied from {cameraId}. You can edit each zone before starting.</p>}
                        {reviewingCameraMap && !reviewMap && <button type="button" className="button button-secondary"
                          onClick={() => setReviewingCameraMap(false)}>Discard saved map preview</button>}
                        {(!cameraIssue || saveCameraMap) && !reviewingCameraMap && <label className="camera-save">
                          <input type="checkbox" checked={saveCameraMap} disabled={startBusy || (!saveCameraMap && !validCameraId)}
                            onChange={event => setSaveCameraMap(event.target.checked)} />
                          Save this reviewed map for future recordings from this camera
                        </label>}
                      </>}
                    </section>
                    <ZoneEditor key={analysisId} previewUrl={previewUrl} zones={zones} onZonesChange={updated => {
                      setZones(updated);
                      if (!updated.length) setUsingCameraMap(false);
                    }}
                      scene={preview?.zone_suggestions}
                      onDraftChange={setPendingZoneEdits} onPreviewExpired={refreshPreview}
                      savedMapReview={reviewMap && {
                        config: reviewMap,
                        onApply: () => {
                          setZones(reviewMap.zones);
                          setUsingCameraMap(true);
                          setReviewingCameraMap(false);
                        },
                        onCancel: () => setReviewingCameraMap(false),
                      }} />
                  </>
                ) : <section className="zone-editor" role="status"><h2>{previewError || "Loading the zone preview..."}</h2></section>}
                {previewError && <button className="button button-secondary" type="button" onClick={() => void refreshPreview()}>Retry preview</button>}
                {previewUrl && <div className="start-row">
                  <p>{pendingZoneEdits ? "Save or clear your draft before starting." : zones.length ?
                    `${zones.length} saved ${zones.length === 1 ? "zone" : "zones"}` : "Save at least one zone to continue."}</p>
                  <button className="button button-primary" type="button" disabled={cannotStart}
                    onClick={() => void startAnalysis()}>{startBusy ? "Starting..." : "Start analysis"}</button>
                </div>}
                {startMessage && <p className="status-note" role="status">{startMessage}</p>}
              </>
            )}
            {status === "completed" && page === "workspace" && <ResultsPanel key={analysisId} api={api} analysisId={analysisId} replay />}
            {actionError && <p className="inline-error" role="alert">{actionError}</p>}
          </div>
        </section>
      </main>
      <footer><span>CrowdGuard AI</span><span>Use zone assessments alongside venue safety procedures.</span></footer>
    </div>
  );
}

function pageFromHash(hash: string) {
  if (hash === "#videos") return "videos";
  if (hash === "#live") return "live";
  if (hash === "#monitor") return "monitor";
  if (hash === "#ready-videos") return "ready";
  if (hash === "#processed-videos" || hash.startsWith("#processed-videos/")) return "processed";
  return "workspace";
}

function browserStorage(): KeyValueStorage {
  try {
    return window.sessionStorage;
  } catch {
    const values = new Map<string, string>();
    return {
      getItem: (key) => values.get(key) ?? null,
      setItem: (key, value) => { values.set(key, value); },
      removeItem: (key) => { values.delete(key); },
    };
  }
}
