import { useState } from "react";
import { ApiError, type CrowdGuardApi, type IncidentReview, type ResultsResponse, type ZoneWindowResult } from "../../api";
import { formatRisk, formatTime, handoffText, nextPending, reviewLabels, reviewQueue, type Item } from "./incidentReview";
import "./incidentReview.css";

interface Props {
  api: CrowdGuardApi;
  result: ResultsResponse;
  densityTiers: boolean;
  canPlay: boolean;
  onReplay(row: ZoneWindowResult): Promise<void>;
}

export function IncidentQueue({ api, result, densityTiers, canPlay, onReplay }: Props) {
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState("");
  const [status, setStatus] = useState<IncidentReview["status"]>("open");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [conflict, setConflict] = useState(false);
  const current = items.find(item => item.key === selected);
  const pending = items.filter(item => item.review.status !== "reviewed").length;
  const next = nextPending(items, selected);
  const dirty = current && (status !== current.review.status || note !== current.review.note);

  function select(item: Item) {
    setSelected(item.key);
    setStatus(item.review.status);
    setNote(item.review.note);
    setMessage("");
    setError("");
    setConflict(false);
  }

  async function load(exportReport = false) {
    setBusy(true);
    setError("");
    try {
      const queue = reviewQueue(result, await api.getIncidentReviews(result.analysis_id));
      if (!queue.length) throw new Error("No matching escalations");
      setItems(queue);
      select(queue.find(item => item.key === selected) ?? queue[0]);
      if (exportReport) {
        const body = handoffText(result, queue, densityTiers);
        const url = URL.createObjectURL(new Blob([body], { type: "text/plain;charset=utf-8" }));
        const link = document.createElement("a");
        link.href = url;
        link.download = "crowdguard-handoff.txt";
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch {
      setError("Could not load the latest incident reviews. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!current) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const { run_id, zone_id, window_index, revision } = current.review;
      const saved = await api.saveIncidentReview(result.analysis_id, {
        run_id, zone_id, window_index, revision, status, note: note.trim(),
      });
      const queue = reviewQueue(result, items.map(item => item === current ? saved : item.review));
      setItems(queue);
      select(queue.find(item => item.key === selected)!);
      setMessage("Review saved");
    } catch (cause) {
      const stale = cause instanceof ApiError && cause.status === 409;
      setConflict(stale);
      setError(stale ? "Another edit was saved. Copy your draft before reloading the saved review."
        : "Review could not be saved. Your draft is still here.");
    } finally {
      setBusy(false);
    }
  }

  return <details className="incident-queue" onToggle={event => {
    if (event.currentTarget.open && !dirty && !busy) void load();
  }}>
    <summary>Review incidents {items.length > 0 && <span>{pending} pending · {items.length} total</span>}</summary>
    <div className="incident-body" aria-busy={busy}>
      {busy && !current && <p role="status">Loading incidents…</p>}
      {error && <p role="alert" className="inline-error">{error}</p>}
      {error && (!current || conflict) && <button type="button" className="button button-quiet"
        disabled={busy} onClick={() => void load()}>{conflict ? "Discard draft and reload" : "Retry"}</button>}
      {current && <>
        <div className="incident-row">
          <label>Incident
            <select disabled={busy || dirty} value={selected} onChange={event => select(items.find(item => item.key === event.target.value)!)}>
              {items.map(({ key, row, review }) => <option key={key} value={key}>
                {formatRisk(row.assessment.level, densityTiers)} · {row.zone_id} · {formatTime(row.window.end_s)} · {reviewLabels[review.status]}
              </option>)}
            </select>
          </label>
          <button className="button button-quiet" type="button" disabled={!canPlay}
            onClick={() => void onReplay(current.row).catch(() => setError("Use the video controls to resume playback."))}>
            Replay incident
          </button>
        </div>
        <p><strong>{current.row.zone_id}</strong> · {formatRisk(current.row.assessment.level, densityTiers)} at {formatTime(current.row.window.end_s)}
          {typeof current.row.features.values.people_count_end === "number" && " · " + current.row.features.values.people_count_end + " tracked"}
          {typeof current.row.features.values.density_people_per_m2 === "number" && " · " + current.row.features.values.density_people_per_m2.toFixed(2) + " people/m²"}
          {" · "}{current.row.assessment.assessment_status}</p>
        <div className="incident-row">
          <label>Review status
            <select disabled={busy} value={status} onChange={event => setStatus(event.target.value as IncidentReview["status"])}>
              {Object.entries(reviewLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label>Operator note
            <input type="text" maxLength={500} autoComplete="off" disabled={busy} value={note}
              onChange={event => setNote(event.target.value)} placeholder="Optional · Avoid personal details" />
          </label>
        </div>
        <div className="incident-row">
          <button type="button" className="button button-primary" disabled={!dirty || busy || conflict} onClick={() => void save()}>Save review</button>
          {dirty && !conflict && <button type="button" className="button button-quiet" disabled={busy} onClick={() => select(current)}>Discard changes</button>}
          {next && <button type="button" className="button button-quiet" disabled={dirty || busy} onClick={() => select(next)}>Next pending</button>}
          <button type="button" className="button button-quiet" disabled={dirty || busy} onClick={() => void load(true)}>Download handoff</button>
        </div>
        <p role="status">{dirty ? "Unsaved changes" : message || "Review status does not change the risk level."}</p>
      </>}
    </div>
  </details>;
}
