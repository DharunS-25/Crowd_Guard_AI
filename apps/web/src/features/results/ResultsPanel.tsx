import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ArtifactName, CrowdGuardApi, ResultsResponse, ZoneWindowResult } from "../../api";
import { occupancySummary, sortWindows, windowAtTime } from "./windowSync";
import { explainRiskReadiness } from './riskReadiness';
import { WindowMeasurements } from "./WindowMeasurements";
import { cautionEntries, riskIntervals, playCautionTone } from "./cautionAlerts";
import { countReview } from "./countReview";
import { capacityReview, outcomeText, outlookText } from "./capacity";
import { askVideo, type VideoAnswer } from "./askVideo";
import { IncidentQueue } from "./IncidentQueue";
import { RecordingTimeline } from "./RecordingTimeline";
import { recordingTimeline } from "./timeline";
import { formatRisk, formatTime } from "./incidentReview";

const ARTIFACTS: ArtifactName[] = [
  "results.json", "features.csv", "zone_risk.csv", "overlay_manifest.json", "annotated.mp4", "manifest.json",
];

interface ResultsPanelProps {
  api: CrowdGuardApi;
  analysisId: string;
  replay?: boolean;
}

export function ResultsPanel({ api, analysisId, replay = false }: ResultsPanelProps) {
  const [result, setResult] = useState<ResultsResponse | null>(null);
  const [videoUrl, setVideoUrl] = useState("");
  const replaySpan = useRef<{ start: number; end: number } | null>(null);
  const [videoError, setVideoError] = useState("");
  const [selectedZone, setSelectedZone] = useState("");
  const [playbackTime, setPlaybackTime] = useState(0);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [downloading, setDownloading] = useState<ArtifactName | null>(null);
  const [videoRefreshTried, setVideoRefreshTried] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const pendingSeek = useRef<number | null>(null);
  const audioRef = useRef<AudioContext | null>(null);
  const clipSource = useRef<AudioBufferSourceNode | undefined>(undefined);
  const lastPlayedTime = useRef<number | null>(null);
  const [sound, setSound] = useState<"off" | "enabling" | "on" | "unavailable">("off");
  const [lastAlert, setLastAlert] = useState("");
  const [alarmClip, setAlarmClip] = useState<{ name: string; buffer: AudioBuffer } | null>(null);
  const [clipLoading, setClipLoading] = useState(false);
  const [clipError, setClipError] = useState("");
  const [answer, setAnswer] = useState<VideoAnswer | null>(null);

  useEffect(() => () => {
    const context = audioRef.current;
    audioRef.current = null;
    if (context && context.state !== "closed") void context.close().catch(() => {});
  }, []);

  useEffect(() => {
    let active = true;
    const load = async () => {
      setLoading(true);
      setError("");
      try {
        let firstPage: ResultsResponse | null = null;
        let cursor: string | undefined;
        const windows: ZoneWindowResult[] = [];
        const seenCursors = new Set<string>();
        do {
          const page = await api.getResults(analysisId, cursor);
          firstPage ??= page;
          windows.push(...page.windows);
          cursor = page.next_cursor ?? undefined;
          if (cursor && seenCursors.has(cursor)) throw new Error("The results cursor repeated; reload the analysis.");
          if (cursor) seenCursors.add(cursor);
        } while (cursor);
        if (!firstPage) throw new Error("No analysis results were returned.");
        if (active) {
          setResult({ ...firstPage, windows: sortWindows(windows), next_cursor: null });
          setSelectedZone(firstPage.windows[0]?.zone_id ?? "");
        }
      } catch (caught) {
        if (active) setError(caught instanceof Error ? caught.message : "Analysis results could not be loaded.");
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => { active = false; };
  }, [api, analysisId]);

  const refreshVideo = useCallback(async () => {
    setVideoError("");
    try {
      const link = await api.getArtifact(analysisId, "annotated.mp4");
      setVideoUrl(link.url);
    } catch (caught) {
      setVideoUrl("");
      setVideoError("The annotated video is temporarily unavailable.");
    }
  }, [api, analysisId]);

  useEffect(() => {
    if (result) void refreshVideo();
  }, [result, refreshVideo]);

  const sortedWindows = useMemo(() => result?.windows ?? [], [result]);
  const highlights = useMemo(() => riskIntervals(sortedWindows), [sortedWindows]);
  const cautions = useMemo(() => replay ? highlights.filter(item => item.level === "MEDIUM") : [], [replay, highlights]);
  const activeCautions = cautionEntries(cautions, null, playbackTime);
  const zoneIds = useMemo(() => [...new Set(sortedWindows.map((row) => row.zone_id))], [sortedWindows]);
  const zoneRows = useMemo(() => sortedWindows.filter((row) => row.zone_id === (selectedZone || zoneIds[0])), [sortedWindows, selectedZone, zoneIds]);
  const currentWindows = sortedWindows.filter(row => row.window.start_s <= playbackTime && playbackTime < row.window.end_s);
  const activeWindow = windowAtTime(sortedWindows, playbackTime, selectedZone || zoneIds[0]);
  const occupancy = occupancySummary(activeWindow);
  const insufficientCount = sortedWindows.filter((row) => row.assessment.level === "INSUFFICIENT_DATA").length;
  const riskReadiness = explainRiskReadiness(sortedWindows.filter(row => row.assessment.level === 'INSUFFICIENT_DATA').flatMap(row => [...(row.assessment.reason_codes ?? []), ...(row.data_quality.warnings ?? [])]));
  const review = useMemo(() => countReview(sortedWindows), [sortedWindows]);
  const capacityEvents = useMemo(() => capacityReview(sortedWindows), [sortedWindows]);
  const timeline = useMemo(() => recordingTimeline(sortedWindows, capacityEvents), [sortedWindows, capacityEvents]);
  const missed = capacityEvents.filter(event => event.outcome === "No advance warning").length;
  const { peak, rises, score } = review;
  const largest = rises[0];

  const download = async (name: ArtifactName) => {
    setDownloading(name);
    setError("");
    try {
      const link = await api.getArtifact(analysisId, name);
      const anchor = document.createElement("a");
      anchor.href = link.url;
      anchor.rel = "noreferrer";
      anchor.download = `crowdguard-${analysisId}-${name}`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : `Could not prepare ${name} for download.`);
    } finally {
      setDownloading(null);
    }
  };

  const seekZone = (zone: string, time: number) => {
    replaySpan.current = null;
    setSelectedZone(zone);
    setPlaybackTime(time);
    const video = videoRef.current;
    if (!video || !video.readyState || video.error || pendingSeek.current !== null) {
      pendingSeek.current = time;
    } else {
      video.currentTime = time;
    }
  };

  const seekTo = (row: ZoneWindowResult, atEnd = false) => {
    const time = atEnd ? Math.max(row.window.start_s, row.window.end_s - 1 / (result?.source.fps || 30)) : row.window.start_s;
    seekZone(row.zone_id, time);
  };

  const toggleSound = async () => {
    if (sound === "on") {
      clipSource.current?.stop();
      setSound("off");
      return;
    }
    setSound("enabling");
    try {
      const context = audioRef.current ??= new AudioContext();
      await context.resume();
      if (audioRef.current !== context) return;
      lastPlayedTime.current = null;
      setSound(context.state === "running" ? "on" : "unavailable");
    } catch {
      setSound("unavailable");
    }
  };

  const selectAlarm = async (file: File) => {
    setClipError("");
    if (file.size > 5 * 1024 * 1024) {
      setClipError("Choose an alarm sound smaller than 5 MB.");
      return;
    }
    setClipLoading(true);
    try {
      const context = audioRef.current ??= new AudioContext();
      const buffer = await context.decodeAudioData(await file.arrayBuffer());
      if (audioRef.current === context) {
        clipSource.current?.stop();
        setAlarmClip({ name: file.name, buffer });
      }
    } catch {
      setClipError("This audio file could not be read. Try an MP3 or WAV.");
    } finally {
      setClipLoading(false);
    }
  };

  const playAlarm = (context: AudioContext) => {
    clipSource.current?.stop();
    clipSource.current = playCautionTone(context, alarmClip?.buffer);
  };

  const testSound = async () => {
    setClipError("");
    try {
      const context = audioRef.current ??= new AudioContext();
      await context.resume();
      if (audioRef.current === context && context.state === "running") playAlarm(context);
    } catch {
      setClipError("Sound couldn’t start. Try again.");
    }
  };

  const updatePlayback = (video: HTMLVideoElement) => {
    const time = video.currentTime;
    setPlaybackTime(time);
    if (replaySpan.current && time >= replaySpan.current.end && !video.seeking) {
      replaySpan.current = null;
      video.pause();
      return;
    }
    if (!replay || video.paused || video.seeking || video.ended) return;
    const entered = cautionEntries(cautions, lastPlayedTime.current, time);
    lastPlayedTime.current = time;
    if (!entered.length) return;
    const zones = [...new Set(entered.map(item => item.zone))];
    setLastAlert(`Caution in ${zones.join(", ")} at ${formatTime(time)}`);
    if (sound === "on" && audioRef.current?.state === "running") playAlarm(audioRef.current);
  };

  if (loading) return <section className="results-card" role="status"><h2>Preparing analysis results…</h2><div className="skeleton-line" /><div className="skeleton-video" /></section>;
  if (error && !result) return <section className="results-card"><h2>Results unavailable</h2><p className="inline-error" role="alert">{error}</p></section>;
  if (!result) return null;

  const demonstration = result.policy.assessment_status === "DEMONSTRATION" || result.models.some((model) => model.validation_status === "DEMONSTRATION");
  const experimental = result.models.some((model) => model.validation_status === "EXPERIMENTAL" || model.eligible_for_severity === false);
  const densityTiers = result.policy.id === "crowdguard-default" && result.policy.version === "0.2.0";
  const hasMeasurements = result.feature_schema.columns.includes("density_people_per_m2");
  const trend = result.models.find(m => m.model_id === "crowdguard-count-trend" && m.label_space === "count_direction_v1");
  const comparison = score.total
    ? `Count direction matched ${score.correct} of ${score.total} observations. Predicting no change matched ${score.unchanged} of ${score.total}.`
    : "No forecasts could be scored against a following valid window.";
  const downloadBrief = () => {
    const lines = [
      "CrowdGuard | Video review", result.source.display_name,
      `Analysis ${result.analysis_id} · Run ${result.run_id}`,
      `Policy ${result.policy.id} v${result.policy.version} · ${result.policy.assessment_status}`,
      "Times refer to the recorded video. Tracked counts may miss people or change with occlusion.",
      "These observations cannot establish venue safety or authorize admissions.", "",
      `${zoneIds.length} zones · ${sortedWindows.length} zone windows · ${insufficientCount} with insufficient risk data`,
      `${review.skipped} windows excluded from count comparisons due to missing or unreliable observations.`,
      peak ? `Highest tracked count · ${peak.row.zone_id} · ${peak.count} at ${formatTime(peak.row.window.end_s)}` : "No reliable tracked count.",
      "", "Largest observed increase per zone",
      ...rises.map(({ from, to, delta }) => `${to.row.zone_id} · +${delta} · ${from.count} to ${to.count} · ${formatTime(from.row.window.end_s)}–${formatTime(to.row.window.end_s)}`),
      ...(!rises.length ? ["No increase observed in comparable windows."] : []),
      "", "Recorded risk highlights, highest level first",
      ...highlights.map(h => `${formatRisk(h.level, densityTiers)} · ${h.zone} · ${formatTime(h.start)}–${formatTime(h.end)}`),
      ...(!highlights.length ? ["No elevated intervals recorded. Review any missing risk data separately."] : []),
      ...(capacityEvents.length ? ["", "Experimental capacity review · outcomes use tracked counts",
        ...capacityEvents.map(({ row, outcome, explanation }) =>
          `${row.zone_id} · ${formatTime(row.window.end_s)} · ${outlookText(row.capacity_outlook!)} · ${outcomeText(row, outcome)} · ${explanation}`)] : []),
      ...(trend ? ["", "Experimental next-window count forecast", trend.model_id + " " + trend.model_version,
        comparison, `${score.ties} tied predictions excluded. Scores compare with detector counts only.`] : []),
    ];
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" }));
    link.download = "crowdguard-review.txt";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };

  return (
    <section className="results-card" aria-labelledby="results-heading">
      <div className="section-heading results-heading">
        <h2 id="results-heading">{result.source.display_name}</h2>
      </div>
      {demonstration && <div className="notice notice-demo"><span>DEMONSTRATION</span><p>These levels come from fixture/demo evidence. They are not validated venue safety predictions.</p></div>}
      {densityTiers && <div className="notice notice-experimental"><span>EXPERIMENTAL DENSITY TIERS</span><p>Low, Caution, High and Critical describe estimated crowd density for each zone and interval. These thresholds have no venue-specific validation.</p></div>}
      {experimental && <div className="notice notice-experimental"><span>EXPERIMENTAL MODEL EVIDENCE</span><p>Model evidence is listed separately and does not drive the zone color unless the model is explicitly eligible.</p></div>}
      {insufficientCount > 0 && <div className="notice notice-unknown"><span>INSUFFICIENT DATA · {insufficientCount} windows</span><p><strong>{riskReadiness.title}.</strong> {riskReadiness.message}</p></div>}
      {insufficientCount > 0 && !densityTiers && result.models.length === 0 && <p className="muted">Person tracking produced observations, but this run has no crowd severity model. Configure a validated risk model or sourced venue thresholds to assess potential risk.</p>}

      <div className="results-grid">
        <div className="video-column">
          <div className="video-shell">
            {videoUrl ? (
              <video
                ref={videoRef}
                id="annotated-video"
                src={videoUrl}
                controls
                tabIndex={0}
                aria-label="Annotated crowd analysis video"
                playsInline
                preload="metadata"
                onLoadedMetadata={({ currentTarget }) => {
                  if (pendingSeek.current !== null) {
                    currentTarget.currentTime = pendingSeek.current;
                    pendingSeek.current = null;
                  }
                }}
                onTimeUpdate={(event) => updatePlayback(event.currentTarget)}
                onPlaying={(event) => updatePlayback(event.currentTarget)}
                onSeeking={({ currentTarget }) => {
                  lastPlayedTime.current = null;
                  setLastAlert("");
                  const span = replaySpan.current;
                  if (span && Math.abs(currentTarget.currentTime - span.start) > 0.25) replaySpan.current = null;
                }}
                onPause={() => { replaySpan.current = null; }}
                onError={({ currentTarget }) => {
                  pendingSeek.current ??= currentTarget.currentTime;
                  if (!videoRefreshTried) {
                    setVideoRefreshTried(true);
                    void refreshVideo();
                  } else {
                    setVideoUrl("");
                    setVideoError("The annotated video could not be played.");
                  }
                }}
              />
            ) : <div className="video-placeholder" role="status">
              {videoError ? <>
                <p>{videoError}</p>
                <button className="button button-secondary" type="button" onClick={() => {
                  setVideoRefreshTried(false);
                  void refreshVideo();
                }}>Retry video</button>
              </> : "Loading annotated video…"}
            </div>}
          </div>
          <div className="video-caption"><span>Annotated video · overlays follow the stored zone windows</span><span>{playbackTime.toFixed(1)}s</span></div>
          <RecordingTimeline events={timeline} zones={zoneIds} densityTiers={densityTiers} canSeek={Boolean(videoUrl)}
            activeWindow={activeWindow}
            onSeek={({ row }) => {
              videoRef.current?.pause();
              seekTo(row, true);
            }} />
          {highlights.length > 0 && <IncidentQueue api={api} result={result} densityTiers={densityTiers}
            canPlay={Boolean(videoUrl)} onReplay={async row => {
              const video = videoRef.current;
              if (!video) return;
              const start = Math.max(0, row.window.end_s - 5);
              seekZone(row.zone_id, start);
              replaySpan.current = { start, end: row.window.end_s + 5 };
              video.scrollIntoView({ block: "nearest" });
              await video.play();
            }} />}
          <form className="ask-video" aria-label="Ask this video" onSubmit={event => {
            event.preventDefault();
            const query = new FormData(event.currentTarget).get("question");
            setAnswer(askVideo(String(query ?? ""), sortedWindows, densityTiers));
          }}>
            <label htmlFor="video-question">Ask this video</label>
            <div>
              <input id="video-question" name="question" type="search" maxLength={200} required
                placeholder="When was it busiest?" autoComplete="off" list="review-questions"
                aria-describedby="question-help" onChange={() => setAnswer(null)} />
              <button className="button button-primary" type="submit">Find</button>
            </div>
            <datalist id="review-questions">
              <option value="Which zone reached High first?" />
              <option value="When was the largest increase?" />
              <option value="Which zone stayed at Caution longest?" />
              <option value="Was a venue limit exceeded?" />
              {zoneIds.map(zone => <option key={zone} value={`Peak count in "${zone}"`} />)}
            </datalist>
            <small id="question-help">Search saved measurements locally. Try “Which zone reached High first?” or
              {zoneIds.length ? ` “Count in "${zoneIds[0]}" at 0:01”.` : " “Largest increase”."}</small>
            <div role="status">
              {answer && <p>{answer.text} {answer.row &&
                <button className="time-button" type="button" onClick={() => {
                  if (!answer.row) return;
                  seekTo(answer.row, answer.atEnd);
                  videoRef.current?.focus({ preventScroll: true });
                  videoRef.current?.scrollIntoView({ block: "nearest" });
                }}>Review {formatTime(answer.row.window.start_s)}–{formatTime(answer.row.window.end_s)}</button>}</p>}
            </div>
          </form>
          {highlights.length > 0 && (
            <details className="playback-alert-list risk-highlights">
              <summary>Risk highlights ({highlights.length}) · Highest recorded level {formatRisk(highlights[0].level, densityTiers)}</summary>
              {(result.incident_clip_count ?? 0) > 0 && (
                <div className="incident-download">
                  <p>Annotated clips include up to five seconds before and after each escalation. Nearby alerts share a clip. The ZIP includes zone details and timestamps.</p>
                  <button type="button" className="button button-quiet"
                    disabled={downloading === "incident_clips.zip"}
                    onClick={() => void download("incident_clips.zip")}>
                    {downloading === "incident_clips.zip" ? "Preparing…" :
                      `Download ${result.incident_clip_count} incident ${result.incident_clip_count === 1 ? "clip" : "clips"} (ZIP)`}
                  </button>
                </div>
              )}
              <ul aria-label="Risk intervals, highest level first">
                {highlights.map(({ zone, start, end, level }) => (
                  <li key={`${zone}:${start}`}>
                    <button type="button" className="button button-quiet" disabled={!videoUrl}
                      aria-current={selectedZone === zone && start <= playbackTime && playbackTime < end ? "true" : undefined}
                      onClick={() => seekZone(zone, start)}>
                      <span className={`live-level ${level}`}>{formatRisk(level, densityTiers)}</span>
                      <strong>{zone}</strong>
                      <span>{formatTime(start)}–{formatTime(end)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </details>
          )}
          <section className="current-zones" aria-label="Zones at current playback time">
            <h3>Zone status</h3>
            {currentWindows.length ? <ul>
              {currentWindows.map(row => <li key={row.zone_id}>
                <strong>{row.zone_id}</strong>
                <span className={`live-level ${row.assessment.level}`}>{formatRisk(row.assessment.level, densityTiers)}</span>
                <span>{formatValue(row.features.values.people_count_end)} people</span>
                {row.capacity_outlook && <small className={row.capacity_outlook.state === "approaching" ? "projected-limit" : ""}>
                  {outlookText(row.capacity_outlook)}{row.capacity_outlook.state === "approaching" && " · Experimental"}
                </small>}
                {review.forecasts.has(row) && <small>Prior forecast · {review.forecasts.get(row) === "tie" ?
                  "No clear direction" : review.forecasts.get(row)?.toLowerCase()} · Experimental</small>}
              </li>)}
            </ul> : <p className="muted">No zone measurements at this playback time.</p>}
          </section>
          {capacityEvents.length > 0 && <details className="playback-alert-list capacity-history">
            <summary>Capacity review · {capacityEvents.length - missed} {capacityEvents.length - missed === 1 ? "warning" : "warnings"} · {missed} {missed === 1 ? "unpredicted crossing" : "unpredicted crossings"}</summary>
            <p>Experimental estimates use video time and tracked counts. Select a warning or crossing to inspect the recorded zone. Each crossing counts once.</p>
            <ul>{capacityEvents.map(({ row, outcome, explanation }) =>
              <li key={JSON.stringify([row.camera_id, row.zone_id, row.window.index])}>
                <button type="button" className="button button-quiet" disabled={!videoUrl} onClick={() => {
                  videoRef.current?.pause();
                  seekTo(row, true);
                  videoRef.current?.scrollIntoView({ block: "nearest" });
                }}>
                  <strong>{row.zone_id} · {formatTime(row.window.end_s)}</strong>
                  <span>{outlookText(row.capacity_outlook!)}</span>
                  <span>{outcomeText(row, outcome)}</span>
                  <span style={{ flexBasis: "100%", fontWeight: 400, lineHeight: 1.5 }}>{explanation}</span>
                </button>
              </li>)}</ul>
          </details>}
          <section className="count-review" aria-label="Automatic video review">
            <header><h3>Video brief</h3>
              <button type="button" className="button button-quiet" onClick={downloadBrief}>Download brief</button>
            </header>
            <div className="count-moments">
              {largest && <button type="button" onClick={() => seekTo(largest.to.row)}>
                <span>Largest count increase</span>
                <strong>+{largest.delta} · {largest.to.row.zone_id}</strong>
                <span>{largest.from.count} to {largest.to.count} people · {formatTime(largest.from.row.window.end_s)}–{formatTime(largest.to.row.window.end_s)}</span>
              </button>}
              {peak && <button type="button" onClick={() => seekTo(peak.row, true)}>
                <span>Peak tracked count</span>
                <strong>{peak.count} · {peak.row.zone_id}</strong>
                <span>Review peak interval {formatTime(peak.row.window.start_s)}–{formatTime(peak.row.window.end_s)}</span>
              </button>}
            </div>
            <p>{peak ? "Select a moment to review it. Tracking changes can reflect occlusion or camera movement." :
              "No reliable counts to compare."} {review.skipped > 0 && `${review.skipped} windows excluded from count comparisons.`}</p>
            {trend && <details>
              <summary>Experimental count forecast · {score.total} comparisons</summary>
              <p>{comparison} {score.ties > 0 && `${score.ties} ties excluded.`}</p>
              <p>Each zone uses its last {trend.sequence_length} valid consecutive counts to estimate the next direction.
                Scores compare against tracked counts in this video. Forecasts never change risk tiers or alarms.</p>
            </details>}
          </section>
          {replay && (
            <section className="playback-alerts" aria-labelledby="playback-alerts-heading">
              <div className="playback-alerts-header">
                <div><h3 id="playback-alerts-heading">Caution alerts</h3><p>Plays a short alarm as each zone enters Caution during replay.</p></div>
                <button className="button button-secondary" type="button" aria-pressed={sound === "on"}
                  disabled={!cautions.length || sound === "enabling"} onClick={() => void toggleSound()}>
                  {sound === "on" ? "Mute alert sound" : "Enable alert sound"}
                </button>
              </div>
              {sound === "unavailable" && <p className="inline-error" role="status">Sound couldn’t start. Select Enable alert sound to try again.</p>}
              <details className="playback-alert-list">
                <summary>Alarm sound</summary>
                <div className="alarm-file-controls">
                  <label htmlFor="alarm-file">Choose a local audio file</label>
                  <input id="alarm-file" type="file" accept=".mp3,.wav,.ogg,.m4a,audio/*" disabled={clipLoading}
                    onChange={event => {
                      const file = event.currentTarget.files?.[0];
                      event.currentTarget.value = "";
                      if (file) void selectAlarm(file);
                    }} />
                  <p role="status">{clipLoading ? "Loading audio…" : alarmClip ? `Selected: ${alarmClip.name}` : "Using the default two-tone alarm."}</p>
                  <p>Up to 5 MB. The alarm plays the first 3 seconds and the file stays in this replay.</p>
                  <div>
                    <button type="button" className="button button-secondary" disabled={clipLoading} onClick={() => void testSound()}>Test sound</button>
                    {alarmClip && <button type="button" className="button button-quiet" onClick={() => {
                      clipSource.current?.stop();
                      setAlarmClip(null);
                      setClipError("");
                    }}>Use default sound</button>}
                  </div>
                  {clipError && <p className="inline-error" role="alert">{clipError}</p>}
                </div>
              </details>
              <p className="playback-alert-state" aria-live="off">{activeCautions.length
                ? <><strong>Caution now</strong> {activeCautions.map(item => item.zone).join(", ")}</>
                : lastAlert || (cautions.length ? "No zones at Caution at this time." : "No Caution intervals in this video.")}</p>
              <span className="visually-hidden" role="status" aria-label="New replay alerts">{lastAlert}</span>
            </section>
          )}
        </div>
      </div>
        <details className="run-summary">
          <summary>Downloads and analysis details</summary>
          <p className="small-tag">Run {result.run_id}</p>
          <dl>
            <div><dt>Zones</dt><dd>{zoneIds.length}</dd></div>
            <div><dt>Windows</dt><dd>{sortedWindows.length}</dd></div>
            <div><dt>Policy</dt><dd>{result.policy.id} · v{result.policy.version}</dd></div>
            <div><dt>Features</dt><dd>{result.feature_schema.id} · v{result.feature_schema.version}</dd></div>
          </dl>
          <div className="download-list">
            <p className="eyebrow">Download artifacts</p>
            {ARTIFACTS.map((name) => (
              <button key={name} type="button" onClick={() => void download(name)} disabled={downloading === name}>
                <span>{artifactLabel(name)}</span><span>{downloading === name ? "Preparing…" : "↓"}</span>
              </button>
            ))}
          </div>
        </details>

      {error && <p className="inline-error" role="alert">{error}</p>}
      <div className="table-heading">
        <div><p className="eyebrow">Playback synchronized</p><h3>Zone windows</h3></div>
        <label className="select-label">Zone
          <select value={selectedZone || zoneIds[0] || ""} onChange={(event) => setSelectedZone(event.target.value)}>
            {zoneIds.map((zoneId) => <option key={zoneId} value={zoneId}>{zoneId}</option>)}
          </select>
        </label>
      </div>
      {occupancy && <p className="results-footnote"><strong>{occupancy}</strong></p>}
      <div className="table-wrap" role="region" aria-label="Zone measurements by interval" tabIndex={0}>
        <table>
          <thead><tr><th>Window</th><th>People</th><th>{hasMeasurements ? "People/m²" : "Image density"}</th><th>Mean speed</th><th>{densityTiers ? "Experimental tier" : "Risk assessment"}</th><th>Quality</th>{hasMeasurements && <th>Zone metrics</th>}<th>Evidence</th></tr></thead>
          <tbody>
            {zoneRows.map((row) => {
              const active = activeWindow !== null && activeWindow.zone_id === row.zone_id && activeWindow.window.index === row.window.index;
              const evidenceItems = row.model_evidence ?? [];
              return (
                <tr key={`${row.zone_id}-${row.window.index}`} className={`${active ? "active-row" : ""} risk-row-${row.assessment.level.toLowerCase()}`}>
                  <td><button type="button" className="time-button" onClick={() => seekTo(row)}>{formatTime(row.window.start_s)}–{formatTime(row.window.end_s)}</button></td>
                  <td>{formatValue(row.features.values.people_count_avg)}</td>
                  <td>{hasMeasurements && row.features.values.density_people_per_m2 == null ? "Unavailable" : formatValue(hasMeasurements ? row.features.values.density_people_per_m2 : row.features.values.image_density_proxy_per_10000_px)}</td>
                  <td>{formatValue(row.features.values.mean_speed_px_per_s)} {row.features.values.mean_speed_px_per_s != null && <small>px/s</small>}</td>
                  <td><span className={`risk-chip risk-${row.assessment.level.toLowerCase()}${densityTiers ? ' density-tier' : ''}`}>{formatRisk(row.assessment.level, densityTiers)}</span><small className="reason-codes">{(row.assessment.reason_codes ?? []).join(" · ")}</small></td>
                  <td><span className={`quality-dot quality-${row.data_quality.state.toLowerCase()}`} />{row.data_quality.state}</td>
                  {hasMeasurements && <td><WindowMeasurements row={row} /></td>}
                  <td>{evidenceItems.length ? <details className="evidence-details"><summary>{evidenceItems.length} item{evidenceItems.length === 1 ? "" : "s"}</summary><ul>{evidenceItems.map((evidence) => <li key={evidence.evidence_id}><strong>{evidence.model_id}</strong> · {evidence.label_space}<br />{evidence.inference_status}{evidence.reason ? ` · ${evidence.reason}` : ""}{evidence.probabilities ? <br /> : null}{evidence.probabilities ? Object.entries(evidence.probabilities).map(([label, value]) => `${label}: ${(value * 100).toFixed(1)}%`).join(" · ") : null}</li>)}</ul></details> : <span className="muted">None</span>}</td>
                </tr>
              );
            })}
            {!zoneRows.length && <tr><td colSpan={hasMeasurements ? 8 : 7} className="empty-state">No zone windows were returned.</td></tr>}
          </tbody>
        </table>
      </div>
      <p className="results-footnote">{hasMeasurements ? "Floor density uses the measured area of the zone. Speed and velocity variance use image coordinates. Counterflow and crossflow show the share of moving samples relative to the expected direction." : "Image density is a frame-area proxy. Speed is measured in pixels per second. Zone capacity is unconfigured unless the venue supplied an approved value."}</p>
    </section>
  );
}

function formatValue(value: unknown): string {
  return typeof value === "number" ? value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : value == null ? "—" : String(value);
}

function artifactLabel(name: ArtifactName): string {
  const labels: Record<ArtifactName, string> = {
    "results.json": "Results JSON",
    "features.csv": "Features CSV",
    "zone_risk.csv": "Zone risk CSV",
    "overlay_manifest.json": "Overlay manifest",
    "annotated.mp4": "Annotated MP4",
    "incident_clips.zip": "Incident clips",
    "manifest.json": "Checksums manifest",
  };
  return labels[name];
}
