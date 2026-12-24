import { useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from "react";

import type { CrowdGuardApi } from "../../api";
import {
  cancelUpload,
  readUploadRef,
  uploadVideo,
  type KeyValueStorage,
  type UploadProgress,
  type UploadSessionRef,
} from "./upload";

interface UploadPanelProps {
  api: CrowdGuardApi;
  storage: KeyValueStorage;
  onBusyChange: (busy: boolean) => void;
  onSession: (reference: UploadSessionRef) => void;
  onUploaded: (analysisId: string) => void;
}

export function UploadPanel({ api, storage, onBusyChange, onSession, onUploaded }: UploadPanelProps) {
  const [file, setFile] = useState<File | null>(null);
  const [authorized, setAuthorized] = useState(false);
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [busy, setBusy] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [resumeRef, setResumeRef] = useState<UploadSessionRef | null>(() => readUploadRef(storage));
  const referenceRef = useRef<UploadSessionRef | null>(null);
  const controllerRef = useRef<AbortController | null>(null);

  const chooseFile = (event: ChangeEvent<HTMLInputElement>) => {
    setFile(event.currentTarget.files?.[0] ?? null);
    setError("");
    setMessage("");
  };

  const dropFile = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    const dropped = event.dataTransfer.files[0];
    if (dropped && !busy && !cancelling) {
      setFile(dropped);
      setError("");
      setMessage("");
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!file || !authorized || busy || cancelling) return;
    const controller = new AbortController();
    controllerRef.current = controller;
    setBusy(true);
    onBusyChange(true);
    setProgress(null);
    setError("");
    setMessage(resumeRef ? "Checking saved upload parts…" : "Preparing secure upload…");
    try {
      const result = await uploadVideo({
        file,
        api,
        storage,
        resume: resumeRef ?? undefined,
        signal: controller.signal,
        onSession: (reference) => {
          referenceRef.current = reference;
          setResumeRef(reference);
          onSession(reference);
        },
        onProgress: setProgress,
      });
      setResumeRef(null);
      referenceRef.current = null;
      setMessage("Upload verified. CrowdGuard is checking the video before analysis.");
      onUploaded(result.analysis_id);
    } catch (caught) {
      if (controller.signal.aborted) {
        if (controller.signal.reason === "pause") {
          setMessage("Upload paused. Resume in this tab to keep confirmed parts. Unfinished parts will restart.");
        }
      } else {
        setError(caught instanceof Error ? caught.message : "The video could not be uploaded.");
        setMessage("");
        setResumeRef(readUploadRef(storage));
      }
    } finally {
      setBusy(false);
      if (!controller.signal.aborted || controller.signal.reason === "pause") onBusyChange(false);
      controllerRef.current = null;
    }
  };

  const abort = async () => {
    const reference = referenceRef.current ?? resumeRef;
    if (!reference) return;
    setCancelling(true);
    setError("");
    onBusyChange(true);
    setMessage("Stopping upload and closing the storage session…");
    try {
      await cancelUpload(api, reference, controllerRef.current ?? new AbortController(), storage);
      setResumeRef(null);
      referenceRef.current = null;
      setProgress(null);
      setMessage("Upload cancelled. No further parts will be accepted.");
    } catch (caught) {
      setMessage("");
      setError(caught instanceof Error ? caught.message : "The upload session could not be cancelled.");
    } finally {
      setCancelling(false);
      onBusyChange(false);
    }
  };

  const percent = progress ? Math.floor((progress.bytesUploaded / progress.totalBytes) * 100) : 0;
  const verifying = busy && progress && progress.completedParts === progress.totalParts;
  const canPause = busy && progress && progress.totalParts > 1 && !verifying && !cancelling;

  return (
    <section className="upload-card" aria-labelledby="upload-heading">
      <div className="section-heading">
        <div>
          <h2 id="upload-heading">Upload a video</h2>
        </div>
      </div>
      <form onSubmit={submit}>
        <label className="drop-zone" htmlFor="video-file" onDragOver={(event) => event.preventDefault()} onDrop={dropFile}>
          <span className="upload-glyph" aria-hidden="true">↑</span>
          <strong>{file ? file.name : "Choose a video or drop it here"}</strong>
          <span className="muted">MP4 · MOV · AVI</span>
          {file && <span className="file-size">{formatBytes(file.size)}</span>}
          <input id="video-file" aria-label="Choose a video" type="file" disabled={busy || cancelling} accept="video/mp4,video/quicktime,video/x-msvideo,.mp4,.mov,.avi" onChange={chooseFile} />
        </label>
        <label className="attestation">
          <input type="checkbox" disabled={busy || cancelling} checked={authorized} onChange={(event) => setAuthorized(event.target.checked)} />
          <span>I am authorized to upload and analyze this video.</span>
        </label>
        <div className="upload-actions">
          {canPause ? (
            <button key="pause" className="button button-secondary" type="button" onClick={(event) => {
              // A fast abort can render Resume before the browser's default
              // click action. Never let this same click submit the form.
              event.preventDefault();
              controllerRef.current?.abort("pause");
            }}>Pause upload</button>
          ) : (
            <button key="submit" className="button button-primary" type="submit" disabled={!file || !authorized || busy || cancelling}>
              {cancelling ? "Cancelling…" : verifying ? "Verifying…" : busy ? "Uploading…" : resumeRef ? "Resume upload" : "Upload video"}
            </button>
          )}
          {resumeRef && !verifying && !cancelling && (
            <button className="button button-quiet" type="button" onClick={abort}>Cancel upload</button>
          )}
        </div>
      </form>
      {busy && progress && !cancelling ? (
        <div className="upload-progress">
          <div className="progress-heading"><span role="status">{transferMessage(progress)}</span><strong>{percent}% sent</strong></div>
          <progress value={progress.bytesUploaded} max={progress.totalBytes} aria-label="Video upload progress" aria-valuetext={`${percent}% sent, ${progress.completedParts} of ${progress.totalParts} parts confirmed`} />
          <small>{formatBytes(progress.bytesUploaded)} of {formatBytes(progress.totalBytes)}
            {progress.totalParts > 1 && ` · ${progress.completedParts} of ${progress.totalParts} parts confirmed`}</small>
        </div>
      ) : message && <p className="status-note" role="status">{message}</p>}
      {resumeRef && !file && !cancelling && <p className="status-note">Choose the same video to resume. CrowdGuard will check which parts are already saved.</p>}
      {error && <p className="inline-error" role="alert">{error}</p>}
      <p className="privacy-note">Your video is uploaded to private storage.</p>
    </section>
  );
}

function transferMessage(progress: UploadProgress): string {
  const { waitingPart, retryingPart, totalParts, completedParts, bytesUploaded, totalBytes } = progress;
  if (completedParts === totalParts) return "Verifying the upload…";
  if (waitingPart) {
    const subject = totalParts > 1 ? `Part ${waitingPart}` : "Upload";
    return `${subject} is waiting for storage. Will retry after 30 seconds without progress.`;
  }
  if (retryingPart) return totalParts > 1 ? `Retrying part ${retryingPart}…` : "Retrying upload…";
  if (bytesUploaded === totalBytes) return "Waiting for storage confirmation…";
  return "Uploading to private storage…";
}

function formatBytes(bytes: number): string {
  if (bytes === 0) return "0 B";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(bytes >= 100 * 1024 * 1024 ? 0 : 1)} MB`;
}
