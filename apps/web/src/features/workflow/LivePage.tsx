import { useEffect, useRef, useState } from "react";
import type { CrowdGuardApi, LiveMonitor } from "../../api";
import { playCautionTone } from "../results/cautionAlerts";
import { outlookText } from "../results/capacity";
import { alertTitle, collectAlerts, describeEvent, FeedNumbers, levelNames as names, type AlertMessage } from "./liveAlerts";
import { VoiceAlertQueue } from "./voiceAlerts";
import "./live.css";

type Job = LiveMonitor["jobs"][number];

function Feed({ job, number }: { job: Job; number?: number }) {
  const snap = job.snapshot;
  const forecasts = snap?.zones.filter(zone => zone.capacity_outlook?.state === "approaching") ?? [];
  const percent = Math.round(job.progress * 100);
  const [stale, setStale] = useState(false);
  useEffect(() => {
    setStale(false);
    if (!snap || job.stage !== "decode_detect_track") return;
    const timer = window.setTimeout(() => setStale(true), 30000);
    return () => window.clearTimeout(timer);
  }, [job.stage, snap?.frame_s, snap?.run_id]);
  const current = job.lease_active && !stale && job.stage === "decode_detect_track";
  return <article className="live-feed" aria-label={job.display_name}>
    <header>
      <div><p className="eyebrow">{job.lease_active ? job.stage.replaceAll("_", " ") : "Waiting for worker"}</p>
        <h3>Feed {number} · {job.display_name}</h3><small>{job.analysis_id}</small></div>
      <strong>{percent}%</strong>
    </header>
    <progress value={percent} max="100" aria-label={job.display_name} />
    <div className="live-frame">
      {snap ? <>
        <img alt={"Processing preview of " + job.display_name} src={"data:image/jpeg;base64," + snap.jpeg} />
        <span>Frame {snap.frame_s.toFixed(1)} s</span>
      </> : <p>{job.lease_active ? "Preparing the first frame…" : "No active worker lease"}</p>}
    </div>
    {stale && <p className="inline-error" role="status">No fresh frame for 30 seconds. Showing the last observation.</p>}
    {snap && <section>
      <p className="eyebrow">{snap.window_end_s == null ? "Waiting for a full measurement window" :
        "Last assessed through " + snap.window_end_s.toFixed(2) + " s"}</p>
      <div className="visually-hidden" aria-live="polite" aria-relevant="additions">
        {current && forecasts.map(zone => <span key={JSON.stringify([snap.run_id, zone.zone_id])}>
          {job.display_name}, {zone.zone_id}, experimental forecast, approaching capacity.
        </span>)}
      </div>
      {current && <div>
        {forecasts.map(zone => <div className="capacity-notice" key={zone.zone_id}>
          <strong>{zone.zone_id} · Approaching capacity</strong>
          <span>{outlookText(zone.capacity_outlook!)} · {zone.people} of {zone.capacity} people</span>
          <small>Experimental · Video time at the current trend. Agreement is not a probability.</small>
        </div>)}
      </div>}
      {snap.zones.length > 0 && <div className="live-table" role="region" tabIndex={0}
        aria-label={"Zone readings for " + job.display_name}><table>
        <thead><tr><th>Zone</th><th>People / limit</th><th>People/m²</th><th>Tier</th></tr></thead>
        <tbody>{snap.zones.map(zone => <tr key={zone.zone_id}>
          <td>{zone.zone_id}</td>
          <td>{zone.people} / {zone.capacity ?? "—"}
            {zone.capacity != null && zone.people > zone.capacity && <strong> · {zone.people - zone.capacity} over</strong>}
            {zone.capacity_outlook && zone.capacity_outlook.state !== "approaching" &&
              <small>{outlookText(zone.capacity_outlook)}</small>}</td>
          <td>{zone.density?.toFixed(2) ?? "—"}</td>
          <td><span className={"live-level " + zone.level}>{names[zone.level]}</span>
            {zone.level === "INSUFFICIENT_DATA" && <small>{zone.reasons.includes("NO_DETECTIONS")
              ? "No tracked people in this window" : zone.reasons.includes("PHYSICAL_DENSITY_UNAVAILABLE")
              ? "Measured area unavailable" : zone.reasons.join(", ").replaceAll("_", " ")}</small>}</td>
        </tr>)}</tbody>
      </table></div>}
      {snap.events.length > 0 && <div className="live-events">
        <h4>Recent alerts</h4>
        {snap.events.slice(-4).reverse().map(e => <p key={e.sequence}>
          <span className={"live-level " + e.level}>{names[e.level]}</span> <strong>{e.zone_id}</strong> · Video {e.end_s.toFixed(1)} s
          <small>{describeEvent(e)}</small>
        </p>)}
      </div>}
      <small>{snap.policy} · Counts at window end · Density averaged over window</small>
    </section>}
  </article>;
}

interface MonitorProps {
  api: CrowdGuardApi;
  workerNotice: string;
  active: boolean;
  analyzing: boolean;
}

export function LivePage({ api, workerNotice, active, analyzing }: MonitorProps) {
  const [data, setData] = useState<LiveMonitor>();
  const [error, setError] = useState(false);
  const [sound, setSound] = useState(false);
  const [soundError, setSoundError] = useState(false);
  const [messages, setMessages] = useState<AlertMessage[]>([]);
  const [voice, setVoice] = useState<SpeechSynthesisVoice>();
  const [speak, setSpeak] = useState(false);
  const [desktop, setDesktop] = useState(false);
  const [permissionError, setPermissionError] = useState(false);
  const audio = useRef<AudioContext | null>(null);
  const voiceQueue = useRef(new VoiceAlertQueue());
  const feedNumbers = useRef(new FeedNumbers());
  const [feeds, setFeeds] = useState<ReadonlyMap<string, number>>(new Map());
  const enabled = useRef(false);
  const seen = useRef(new Map<string, number>());
  const preferences = useRef<{ voice?: SpeechSynthesisVoice; desktop: boolean }>({ desktop: false });
  const watching = active || analyzing || sound || desktop;

  useEffect(() => {
    preferences.current = { voice: speak ? voice : undefined, desktop };
    if (!preferences.current.voice) voiceQueue.current.clear();
  }, [speak, voice, desktop]);

  useEffect(() => {
    if (!("speechSynthesis" in window)) return;
    const update = () => setVoice(window.speechSynthesis.getVoices().find(v => v.localService && /^en[-_]/i.test(v.lang)));
    update();
    window.speechSynthesis.addEventListener("voiceschanged", update);
    return () => window.speechSynthesis.removeEventListener("voiceschanged", update);
  }, []);

  useEffect(() => {
    if (!messages.length) return;
    const timer = window.setTimeout(() => setMessages([]), 12_000);
    return () => window.clearTimeout(timer);
  }, [messages]);

  async function toggleDesktop() {
    setPermissionError(false);
    if (desktop) { setDesktop(false); return; }
    try {
      const allowed = await Notification.requestPermission() === "granted";
      setDesktop(allowed);
      setPermissionError(!allowed);
    } catch { setPermissionError(true); }
  }

  async function toggle() {
    if (enabled.current) {
      enabled.current = false;
      voiceQueue.current.clear();
      const context = audio.current;
      audio.current = null;
      void context?.close().catch(() => setSoundError(true));
      setSound(false);
      return;
    }
    try {
      const context = audio.current ??= new AudioContext();
      await context.resume();
      if (audio.current !== context) return;
      if (context.state !== "running") throw new Error("Audio unavailable");
      enabled.current = true;
      setSound(true);
      setSoundError(false);
    } catch { setSoundError(true); }
  }

  useEffect(() => () => {
    void audio.current?.close();
    audio.current = null;
    enabled.current = false;
    voiceQueue.current.clear();
  }, []);

  useEffect(() => {
    if (!watching) {
      setData(undefined);
      setMessages([]);
      return;
    }
    let stopped = false;
    let timer: number;
    let pending: AbortController | undefined;
    async function refresh() {
      const started = performance.now();
      pending = new AbortController();
      const timeout = window.setTimeout(() => pending?.abort(), 2500);
      try {
        const next = await api.getMonitor(pending.signal);
        if (stopped) return;
        const numbers = feedNumbers.current.update(next.jobs);
        const alerts = collectAlerts(next, seen.current, Date.now(), numbers);
        setFeeds(numbers);
        setData(next);
        setError(false);
        if (!alerts.length) return;
        // Keep every simultaneous escalation, even when more than eight
        // zones change in a poll. Bound the history of earlier alerts.
        setMessages(previous => [...alerts, ...previous.slice(0, Math.max(0, 8 - alerts.length))]);
        const first = alerts[0];
        const { voice, desktop } = preferences.current;
        if (enabled.current && audio.current) {
          try {
            if (audio.current.state !== "running") throw new Error("Audio suspended");
            playCautionTone(audio.current);
          } catch { setSoundError(true); }
          if (voice) voiceQueue.current.enqueue(alerts, {
            cancel: () => window.speechSynthesis.cancel(),
            speak: (message, finished) => {
              try {
                const utterance = new SpeechSynthesisUtterance(message);
                utterance.voice = voice;
                utterance.rate = 1.15;
                utterance.onend = finished;
                utterance.onerror = event => {
                  if (event.error !== "canceled" && event.error !== "interrupted") setSoundError(true);
                  finished();
                };
                window.speechSynthesis.speak(utterance);
              } catch {
                setSoundError(true);
                queueMicrotask(finished);
              }
            },
          });
        }
        if (desktop) {
          try {
            const note = new Notification(alertTitle(first), {
              body: [first.source, describeEvent(first.event), ...alerts.slice(1).map(alertTitle)].join("\n"),
              silent: true,
            });
            note.onclick = () => { window.focus(); window.location.hash = "#live"; note.close(); };
          } catch { setDesktop(false); setPermissionError(true); }
        }
      } catch {
        if (!stopped) { setError(true); setData(undefined); }
      } finally {
        window.clearTimeout(timeout);
        if (!stopped) timer = window.setTimeout(refresh, Math.max(100, 500 - (performance.now() - started)));
      }
    }
    void refresh();
    return () => {
      stopped = true;
      pending?.abort();
      window.clearTimeout(timer);
    };
  }, [api, watching]);

  if (!watching) return null;
  const toggleButton = <button className="button button-primary" aria-pressed={sound} onClick={toggle}>
    {sound ? "Mute alerts" : "Enable alert sound"}
  </button>;
  const banner = <div className="live-notices">
    {messages.map(item => <div key={item.id} className={"live-notice " + item.event.level}>
      <strong>{alertTitle(item)}</strong>
      <span>Feed {item.feedNumber} · {item.source} · {describeEvent(item.event)}</span>
      <small>{item.policy}{item.delayMs != null && " · API response ~" + (item.delayMs / 1000).toFixed(2) + " s after assessment"}</small>
    </div>)}
  </div>;
  const errors = <>
    {soundError && <p role="alert">Audio unavailable. Text alerts remain on screen. Check browser sound permissions and re-enable sound.</p>}
    {permissionError && <p role="alert">Desktop notifications unavailable. Check browser permissions.</p>}
    {error && <p className="inline-error" role="alert">Monitor disconnected. Retrying automatically…</p>}
  </>;
  // Keep a single announcement region mounted across dashboard pages. Only
  // newly inserted event IDs are announced, even when the preview updates.
  const announcements = <div role="log" aria-label="New zone alerts" aria-live="assertive"
    aria-relevant="additions" className="visually-hidden">
    {messages.map(item => <p key={item.id}>{item.source} · {alertTitle(item)} · {describeEvent(item.event)}</p>)}
  </div>;
  if (!active) return <>{announcements}<aside className="live-compact" aria-label="Live alerts">
    <div><a href="#live">Live zone alerts</a>{toggleButton}</div>
    {errors}{banner}
  </aside></>;

  return <>{announcements}<section className="live-page">
    <header className="workspace-header">
      <div><h1>Live monitor</h1>
        <p className="live-queue">{data ? data.jobs.filter(j => j.lease_active).length + " active / " + data.queued + " queued" : "Connecting..."}</p></div>
      {toggleButton}
    </header>
    <p>New Caution, High and Critical readings trigger alerts as the worker processes uploaded videos.
      Keep this tab open. Sound stays enabled across dashboard pages.</p>
    <div className="live-options">
      {voice && <label><input type="checkbox" checked={speak} disabled={!sound} onChange={event => {
        const requested = event.target.checked;
        preferences.current.voice = requested ? voice : undefined;
        setSpeak(requested);
        if (!requested) voiceQueue.current.clear();
      }} /> Speak zone and level</label>}
      {"Notification" in window && <label><input type="checkbox" checked={desktop} onChange={() => void toggleDesktop()} />
        Desktop messages with video and zone names</label>}
    </div>
    {workerNotice && <p>{workerNotice}</p>}
    {errors}{banner}
    {error ? null :
      !data ? <p>Checking the queue…</p> : data.jobs.length ?
      <div className="live-grid">{data.jobs.map(job => <Feed key={job.analysis_id} job={job} number={feeds.get(job.analysis_id)} />)}</div> :
      <div className="live-empty"><h3>{data.queued ? "Waiting for a worker" : "No videos processing"}</h3>
        <p>Start a video analysis to see its zones and alerts here.</p>
        <a className="button button-secondary" href="#ready-videos">Open videos ready for zones</a></div>}
  </section></>;
}
