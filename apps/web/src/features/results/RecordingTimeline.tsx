import { useState } from "react";
import { formatRisk, formatTime } from "./incidentReview";
import type { TimelineEvent } from "./timeline";

const labels = { risk: "Risk escalation", warning: "Capacity warning", missed: "Missed crossing" };

interface Props {
  events: TimelineEvent[];
  zones: string[];
  densityTiers: boolean;
  canSeek: boolean;
  activeWindow?: TimelineEvent["row"] | null;
  onSeek: (event: TimelineEvent) => void;
}

export function RecordingTimeline({ events, zones, densityTiers, canSeek, activeWindow, onSeek }: Props) {
  const [zone, setZone] = useState("");
  const [type, setType] = useState("");
  const [selected, setSelected] = useState("");
  const matches = (event: TimelineEvent, z: string, t: string) =>
    (!z || z === event.row.zone_id) && (!t || t === event.kind);
  const visible = events.filter(event => matches(event, zone, type));

  function jump(event: TimelineEvent) {
    setSelected(event.id);
    onSeek(event);
  }

  function filter(z: string, t: string) {
    setZone(z);
    setType(t);
    setSelected("");
    const first = events.find(event => matches(event, z, t));
    if (first && canSeek) jump(first);
  }

  return <section className="recording-timeline" aria-label="Recording timeline">
    <header><h3>Recording timeline</h3><span role="status">{visible.length} of {events.length} events</span></header>
    {events.length === 0 ? <p>No recorded risk escalations, capacity warnings or missed crossings.</p> : <>
      <div className="timeline-filters">
        <label>Timeline zone
          <select value={zone} onChange={e => filter(e.target.value, type)}>
            <option value="">All zones</option>
            {zones.map(id => <option key={id} value={id}>{id}</option>)}
          </select>
        </label>
        <label>Event type
          <select value={type} onChange={e => filter(zone, e.target.value)}>
            <option value="">All events</option>
            {Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
      </div>
      <p>Filtering pauses playback at the first match. Times mark the end of each measurement.</p>
      {visible.length === 0 ? <p>No events match these filters.</p> :
        <ol aria-label="Timeline events">
          {visible.map(event => <li key={event.id}>
            <button type="button" disabled={!canSeek} data-kind={event.kind}
              aria-current={selected === event.id && activeWindow === event.row ? "true" : undefined}
              onClick={() => jump(event)}>
              <span>{formatTime(event.time)}</span>
              <strong>{event.row.zone_id}</strong>
              <span>{labels[event.kind]}</span>
              <span>{event.kind === "risk" ? formatRisk(event.row.assessment.level, densityTiers)
                : event.kind === "warning" ? `Experimental forecast · ${event.outcome}`
                : "Tracked limit reached without warning"}</span>
            </button>
          </li>)}
        </ol>}
    </>}
  </section>;
}
