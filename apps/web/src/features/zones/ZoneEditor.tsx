import { useEffect, useState, type KeyboardEvent, type MouseEvent } from "react";

import type { PreviewFrameLink, ZoneConfigCreate, ZoneConfigResponse } from "../../api";
import { CameraMapReview } from "./CameraMapReview";
import { imageDirections, planningCount, suggestZones, validateZone, zoneReadiness } from './suggestions';

export type ZonePolygon = ZoneConfigCreate["zones"][number];

interface ZoneEditorProps {
  previewUrl: string;
  scene?: PreviewFrameLink["zone_suggestions"];
  zones: ZonePolygon[];
  onZonesChange: (zones: ZonePolygon[]) => void;
  onDraftChange: (pending: boolean) => void;
  onPreviewExpired?: () => void;
  savedMapReview?: { config: ZoneConfigResponse; onApply: () => void; onCancel: () => void };
}

export function ZoneEditor({ previewUrl, scene, zones, onZonesChange, onDraftChange, onPreviewExpired, savedMapReview }: ZoneEditorProps) {
  const [draft, setDraft] = useState<[number, number][]>([]);
  const [loadedPreview, setLoadedPreview] = useState("");
  const [zoneId, setZoneId] = useState(`zone-${zones.length + 1}`);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<'manual' | 'automatic'>('manual');
  const [suggestions, setSuggestions] = useState<ZonePolygon[]>([]);
  const [corner, setCorner] = useState<number | null>(null);
  const available = suggestZones(scene?.zones ?? [], zones);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [area, setArea] = useState("");
  const [areaSource, setAreaSource] = useState("");
  const [density, setDensity] = useState("");
  const [limit, setLimit] = useState("");
  const [limitSource, setLimitSource] = useState("");
  const estimate = planningCount(area, density);
  const saved = zones.map(zone => ({ zone, ready: zoneReadiness(zone) }));
  const complete = saved.filter(({ ready }) => ready.area && ready.capacity && ready.direction).length;
  const [direction, setDirection] = useState<keyof typeof imageDirections | "">("");
  const [keyboardCursor, setKeyboardCursor] = useState<[number, number]>([0.5, 0.5]);
  const pending = Boolean(editingId || draft.length || area || areaSource || limit || limitSource || direction || suggestions.length);
  const previewZones = savedMapReview?.config.zones ?? suggestions;
  useEffect(() => { onDraftChange(pending); }, [onDraftChange, pending]);

  const resetDraft = (nextNumber = zones.length + 1) => {
    setCorner(null);
    setEditingId(null);
    setDraft([]);
    setArea("");
    setAreaSource("");
    setDensity("");
    setLimit("");
    setLimitSource("");
    setDirection("");
    setZoneId(`zone-${nextNumber}`);
    setError("");
  };

  const editZone = (zone: ZonePolygon) => {
    setMode('manual');
    setSuggestions([]);
    setCorner(null);
    setEditingId(zone.zone_id);
    setZoneId(zone.zone_id);
    setDraft(zone.points as [number, number][]);
    setArea(zone.floor_area_m2 == null ? "" : String(zone.floor_area_m2));
    setAreaSource(zone.area_source ?? "");
    setDensity("");
    setLimit(zone.capacity == null ? "" : String(zone.capacity));
    setLimitSource(zone.capacity_source ?? "");
    setDirection(zone.expected_direction ?? "");
    setError("");
  };

  const placePoint = (point: [number, number]) => {
    if (corner === null) {
      setDraft(points => points.length >= 64 ? points : [...points, point]);
    } else {
      setDraft(points => points.map((p, index) => index === corner ? point : p));
      setCorner(null);
    }
    setError("");
  };

  const addPoint = (event: MouseEvent<SVGSVGElement>) => {
    if (mode !== 'manual' || savedMapReview) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const x = Math.min(1, Math.max(0, (event.clientX - bounds.left) / bounds.width));
    const y = Math.min(1, Math.max(0, (event.clientY - bounds.top) / bounds.height));
    placePoint([Number(x.toFixed(5)), Number(y.toFixed(5))]);
  };

  const addKeyboardPoint = (event: KeyboardEvent<SVGSVGElement>) => {
    if (mode !== 'manual' || savedMapReview) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      placePoint(keyboardCursor);
      return;
    }
    const move: [number, number] | null = event.key === "ArrowLeft" ? [-0.02, 0]
      : event.key === "ArrowRight" ? [0.02, 0]
        : event.key === "ArrowUp" ? [0, -0.02]
          : event.key === "ArrowDown" ? [0, 0.02] : null;
    if (move) {
      event.preventDefault();
      setKeyboardCursor(([x, y]) => [
        Math.min(1, Math.max(0, x + move[0])),
        Math.min(1, Math.max(0, y + move[1])),
      ]);
    }
  };

  const saveZone = () => {
    const normalizedId = zoneId.trim().replace(/\s+/g, "-");
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(normalizedId)) {
      setError("Use letters, numbers, dashes or underscores for a zone ID.");
      return;
    }
    if (zones.some((zone) => zone.zone_id === normalizedId && zone.zone_id !== editingId)) {
      setError("Each zone needs a unique ID.");
      return;
    }
    if (draft.length < 3) {
      setError("Add at least three points to draw a zone.");
      return;
    }
    const updated: ZonePolygon = {
      ...zones.find(z => z.zone_id === editingId),
      zone_id: normalizedId,
      points: draft,
      floor_area_m2: area.trim() ? Number(area) : undefined,
      area_source: areaSource.trim() || undefined,
      capacity: limit.trim() ? Number(limit) : undefined,
      capacity_source: limitSource.trim() || undefined,
      expected_direction: direction || undefined,
    };
    const problem = validateZone(updated);
    if (problem) { setError(problem); return; }
    onZonesChange(editingId ? zones.map(z => z.zone_id === editingId ? updated : z) : [...zones, updated]);
    resetDraft(zones.length + (editingId ? 1 : 2));
  };

  return (
    <section className="zone-editor" aria-labelledby="zone-heading">
      <div className="section-heading">
        <div>
          <h2 id="zone-heading">Draw analysis zones</h2>
        </div>
      </div>
      <p className="muted" id="zone-instructions">{savedMapReview ? "Compare the saved outlines with the view in this recording." : mode === 'manual'
        ? "Place at least three corners or choose Automatic layout. Select a corner to move it. Use arrow keys and Enter on the canvas for keyboard placement."
        : "Check the proposed boundaries against the floor. Only accept areas you want to monitor."}</p>
      {!savedMapReview && <div className="zone-mode-options" role="group" aria-label="Zone creation method">
        <button type="button" className="button button-secondary" aria-pressed={mode === 'manual'} onClick={() => { setMode('manual'); setSuggestions([]); }}>Draw manually</button>
        <button type="button" className="button button-secondary" aria-pressed={mode === 'automatic'} disabled={pending && mode === 'manual'} onClick={() => { setMode('automatic'); setError(''); }}>Automatic layout</button>
      </div>}
      {!savedMapReview && mode === 'automatic' && <div className="zone-auto-options">
        <strong>Scene analysis{scene ? ` · ${scene.sampled_frames} frames sampled` : ''}</strong>
        {!available.length ? <p role="status">{!scene
          ? "Scene analysis is unavailable for this recording. Draw manually or upload it again with an analysis worker online."
          : scene.zones.length ? "No more suggestions fit outside your saved zones."
          : "Too few repeated person detections to outline a crowd. Draw the floor areas manually."}</p>
        : <p>Outlines follow repeated person detections and visible edges. Use a fixed camera. Check barriers and add measured areas after accepting.</p>}
        {available.length > 0 && !suggestions.length &&
          <button type="button" className="button button-secondary" onClick={() => setSuggestions(available)}>Preview suggestions</button>}
        {suggestions.length > 0 && <>
          <div className="zone-picks" role="group" aria-label="Choose suggested zones">
            {available.map(zone => <label key={zone.zone_id}><input type="checkbox" checked={suggestions.some(z => z.zone_id === zone.zone_id)}
              onChange={e => setSuggestions(e.target.checked ? [...suggestions, zone] : suggestions.filter(z => z.zone_id !== zone.zone_id))} />{zone.zone_id}</label>)}
          </div>
          <button type="button" className="button button-primary" onClick={() => {
            onZonesChange([...zones, ...suggestions]);
            resetDraft(zones.length + suggestions.length + 1);
            setSuggestions([]);
            setMode('manual');
          }}>Accept suggested zones</button>
          <button type="button" className="button button-quiet" onClick={() => setSuggestions([])}>Discard suggestions</button>
          <span role="status">{suggestions.length} selected · Draft only</span>
        </>}
      </div>}
      <div className="zone-canvas">
        <img src={previewUrl} alt="Extracted video frame for zone mapping"
          onLoad={() => setLoadedPreview(previewUrl)}
          onError={() => { setLoadedPreview(""); onPreviewExpired?.(); }} />
        <svg
          aria-label="Zone drawing canvas"
          aria-describedby="zone-instructions"
          role="application"
          viewBox="0 0 1000 1000"
          preserveAspectRatio="none"
          tabIndex={0}
          onKeyDown={addKeyboardPoint}
          onClick={addPoint}
        >
          {zones.map((zone, index) => zone.zone_id !== editingId &&
            <polygon key={zone.zone_id} className={`zone-shape zone-${index % 4}`} points={toSvgPoints(zone.points)} />)}
          {draft.length > 0 && <polygon className="zone-draft" points={toSvgPoints(draft)} />}
          {previewZones.map(zone => <polygon key={zone.zone_id} className="zone-suggestion" points={toSvgPoints(zone.points)} />)}
          {draft.map(([x, y], index) => <circle className="zone-point" key={index} cx={x * 1000} cy={y * 1000}
            r={corner === index ? 14 : 9} onClick={e => { e.stopPropagation(); setCorner(corner === index ? null : index); setKeyboardCursor([x, y]); }} />)}
          {!savedMapReview && mode === 'manual' && <circle className="keyboard-cursor" cx={keyboardCursor[0] * 1000} cy={keyboardCursor[1] * 1000} r="11" />}
        </svg>
        {[...zones, ...previewZones].map(zone => zone.zone_id !== editingId &&
          <span key={zone.zone_id} className="zone-name" style={{
            left: `${zone.points.reduce((sum, p) => sum + Number(p[0]), 0) * 100 / zone.points.length}%`,
            top: `${zone.points.reduce((sum, p) => sum + Number(p[1]), 0) * 100 / zone.points.length}%`,
          }}>{zone.zone_id}</span>)}
        {!savedMapReview && mode === 'manual' && <span className="canvas-hint">{corner === null ? "Click to place a corner" : "Click to move this corner"}</span>}
      </div>
      {savedMapReview && <CameraMapReview key={savedMapReview.config.id + previewUrl} {...savedMapReview}
        previewLoaded={loadedPreview === previewUrl}
        onApply={() => {
          setMode("manual");
          resetDraft(savedMapReview.config.zones.length + 1);
          savedMapReview.onApply();
        }} />}
      {!savedMapReview && mode === 'manual' && <>{draft.length >= 3 && <div className="zone-controls">
        <label>Move corner <select value={corner ?? ''} onChange={event => {
          const index = event.target.value;
          setCorner(index ? Number(index) : null);
          if (index) setKeyboardCursor(draft[Number(index)]);
        }}>
          <option value="">Add new</option>
          {draft.map((_, i) => <option value={i} key={i}>{i + 1}</option>)}
        </select></label>
        {corner !== null && <button type="button" className="button button-quiet" onClick={() => {
          setDraft(draft.filter((_, i) => i !== corner)); setCorner(null);
        }}>Remove corner</button>}
      </div>}<fieldset className="zone-measurements">
        <legend>Floor area</legend>
        <p>Enter the measured floor area and its source for density-based risk levels. Without a measured area, risk may be insufficient data.</p>
        <div className="measurement-fields area-fields">
          <label>Floor area (m²)<input inputMode="decimal" value={area} onChange={event => setArea(event.target.value)} /></label>
          <label>Area source<input placeholder="e.g. Floor plan, sheet A3" maxLength={500} value={areaSource} onChange={event => setAreaSource(event.target.value)} /></label>
        </div>
        <details className="occupancy-details"><summary>Direction and occupancy planning</summary>
        <div className="measurement-fields">
          <label>Expected direction<select value={direction} onChange={event => setDirection(event.target.value as typeof direction)}>
            <option value="">Unspecified</option>
            {Object.entries(imageDirections).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select></label>
        </div>
        <p>Multiply usable floor area by your planning density. This estimate rounds down and stays in the calculator. Area alone cannot establish safe occupancy.</p>
        <div className="measurement-fields">
          <label>Planning density (people/m²)<input inputMode="decimal" maxLength={32} value={density} onChange={event => setDensity(event.target.value)} /></label>
          <label>Venue limit (people)<input inputMode="numeric" value={limit} onChange={event => setLimit(event.target.value)} /></label>
          <label>Limit source, owner and revision<input maxLength={500} value={limitSource} onChange={event => setLimitSource(event.target.value)} /></label>
        </div>
        <p aria-live="polite">{estimate == null ? 'Enter positive decimal values for area and planning density to estimate headcount.' :
          <><strong>Area estimate · {estimate.toLocaleString()} {estimate === 1 ? 'person' : 'people'}</strong>
          {Number.isSafeInteger(Number(limit)) && Number(limit) > 0 && estimate > Number(limit) && ' · Above the entered venue limit'}</>}</p>
        <p>Only enter a documented limit for this exact zone. It enables occupancy comparisons and experimental time-to-limit warnings.</p>
        </details>
      </fieldset>
      <div className="zone-controls">
        <label className="field-label" htmlFor="zone-id">Zone ID</label>
        <input id="zone-id" value={zoneId} onChange={(event) => setZoneId(event.target.value)} maxLength={64} />
        {draft.length > 0 && <button className="button button-secondary" type="button" onClick={() => { setCorner(null); setDraft((points) => points.slice(0, -1)); }}>Undo point</button>}
        <button className="button button-primary" type="button" onClick={saveZone} disabled={draft.length < 3}>Save zone</button>
        {pending && <button className="button button-quiet" type="button" onClick={() => resetDraft()}>{editingId ? 'Cancel edit' : 'Clear draft'}</button>}
      </div>
      </>}
      {error && <p className="inline-error" role="alert">{error}</p>}
      {zones.length > 0 && (
        <section className="zone-check" aria-label="Zone setup">
          <h3>Zone setup</h3>
          <p role="status">Counts available for all saved zones. {complete} of {zones.length} have all three optional inputs.</p>
          <ul className="zone-list" aria-label="Saved zones">
            {saved.map(({ zone, ready }) => (
              <li key={zone.zone_id}>
                <strong>{zone.zone_id}</strong>
                <div className="zone-inputs">
                  <span data-ready={ready.area}>Area {ready.area ? `${zone.floor_area_m2} m²` : "missing"}</span>
                  <span data-ready={ready.capacity}>Limit {ready.capacity ? `${zone.capacity} people` : "missing"}</span>
                  <span data-ready={ready.direction}>Direction {ready.direction && zone.expected_direction ? imageDirections[zone.expected_direction] : "missing"}</span>
                </div>
                <button type="button" className="button button-quiet" onClick={() => editZone(zone)}>Edit {zone.zone_id}</button>
                <button type="button" className="icon-button" aria-label={`Remove ${zone.zone_id}`} onClick={() => { if (editingId === zone.zone_id) resetDraft(); onZonesChange(zones.filter((item) => item.zone_id !== zone.zone_id)); }}>×</button>
              </li>
            ))}
          </ul>
          <p>Density-based risk needs a measured area and source. Capacity warnings need a documented limit.
            Counterflow and cross-flow checks need an expected direction. You can start with counts alone.</p>
        </section>
      )}
    </section>
  );
}

function toSvgPoints(points: Array<Array<number | unknown>>): string {
  return points.map((point) => `${Number(point[0]) * 1000},${Number(point[1]) * 1000}`).join(" ");
}
