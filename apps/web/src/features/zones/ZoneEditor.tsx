import { useEffect, useState, type KeyboardEvent, type MouseEvent } from "react";

import type { ZoneConfigCreate } from "../../api";
import { imageDirections, planningCount, suggestZones, validateZone } from './suggestions';

export type ZonePolygon = ZoneConfigCreate["zones"][number];

interface ZoneEditorProps {
  previewUrl: string;
  zones: ZonePolygon[];
  onZonesChange: (zones: ZonePolygon[]) => void;
  onDraftChange: (pending: boolean) => void;
  onPreviewExpired?: () => void;
}

export function ZoneEditor({ previewUrl, zones, onZonesChange, onDraftChange, onPreviewExpired }: ZoneEditorProps) {
  const [draft, setDraft] = useState<[number, number][]>([]);
  const [zoneId, setZoneId] = useState(`zone-${zones.length + 1}`);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<'manual' | 'automatic'>('manual');
  const [suggestions, setSuggestions] = useState<ZonePolygon[]>([]);
  const [count, setCount] = useState(3);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [area, setArea] = useState("");
  const [areaSource, setAreaSource] = useState("");
  const [density, setDensity] = useState("");
  const [limit, setLimit] = useState("");
  const [limitSource, setLimitSource] = useState("");
  const estimate = planningCount(area, density);
  const [direction, setDirection] = useState<keyof typeof imageDirections | "">("");
  const [keyboardCursor, setKeyboardCursor] = useState<[number, number]>([0.5, 0.5]);
  const pending = Boolean(editingId || draft.length || area || areaSource || limit || limitSource || direction || suggestions.length);
  useEffect(() => { onDraftChange(pending); }, [onDraftChange, pending]);

  const resetDraft = (nextNumber = zones.length + 1) => {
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

  const addPoint = (event: MouseEvent<SVGSVGElement>) => {
    if (suggestions.length) return;
    const bounds = event.currentTarget.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const x = Math.min(1, Math.max(0, (event.clientX - bounds.left) / bounds.width));
    const y = Math.min(1, Math.max(0, (event.clientY - bounds.top) / bounds.height));
    setDraft((points) => points.length >= 64 ? points : [...points, [Number(x.toFixed(5)), Number(y.toFixed(5))]]);
    setError("");
  };

  const addKeyboardPoint = (event: KeyboardEvent<SVGSVGElement>) => {
    if (suggestions.length) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      setDraft((points) => points.length >= 64 ? points : [...points, keyboardCursor]);
      setError("");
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
      <p className="muted" id="zone-instructions">Place at least three corners and save the zone. With the canvas focused, use arrow keys to move and Enter or Space to place a corner.</p>
      <div className="zone-mode-options" role="group" aria-label="Zone creation method">
        <button type="button" className="button button-secondary" aria-pressed={mode === 'manual'} onClick={() => { setMode('manual'); setSuggestions([]); }}>Draw manually</button>
        <button type="button" className="button button-secondary" aria-pressed={mode === 'automatic'} onClick={() => { setMode('automatic'); resetDraft(); }}>Automatic layout</button>
      </div>
      {mode === 'automatic' && <div className="zone-auto-options">
        <p>Generate a grid of starting regions. After accepting it, edit each zone to fit the visible floor and add its measured area or expected direction.</p>
        <label>Number of regions <select aria-label="Number of automatic regions" value={count} onChange={e => { setCount(Number(e.target.value)); setSuggestions([]); }}>{[2,3,4,5,6].map(n => <option key={n}>{n}</option>)}</select></label>
        <button type="button" className="button button-secondary" disabled={zones.length + count > 32} onClick={() => { setSuggestions(suggestZones(count, zones.map(z => z.zone_id))); setError(''); }}>Preview suggestions</button>
        {suggestions.length > 0 && <>
          <button type="button" className="button button-primary" onClick={() => { onZonesChange([...zones, ...suggestions]); setSuggestions([]); setMode('manual'); }}>Accept suggested zones</button>
          <button type="button" className="button button-quiet" onClick={() => setSuggestions([])}>Discard suggestions</button>
          <p role="status">Draft only. Accept to include these zones in analysis. Existing zones are retained; remove overlaps before starting.</p>
        </>}
      </div>}
      <div className="zone-canvas">
        <img src={previewUrl} alt="Extracted video frame for zone mapping" onError={onPreviewExpired} />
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
          {zones.map((zone, index) => (
            <g key={zone.zone_id}>
              <polygon className={`zone-shape zone-${index % 4}`} points={toSvgPoints(zone.points)} />
              <text className="zone-caption" x={Number(zone.points[0]?.[0] ?? 0) * 1000} y={Number(zone.points[0]?.[1] ?? 0) * 1000 - 10}>
                {zone.zone_id}
              </text>
            </g>
          ))}
          {draft.length > 0 && <polyline className="zone-draft" points={toSvgPoints(draft)} />}
          {suggestions.map(zone => <g key={zone.zone_id}><polygon className="zone-suggestion" points={toSvgPoints(zone.points)} /><text className="zone-caption" x={Number(zone.points[0][0]) * 1000 + 10} y="55">{zone.zone_id} (draft)</text></g>)}
          {draft.map(([x, y], index) => <circle className="zone-point" key={`${x}-${y}-${index}`} cx={x * 1000} cy={y * 1000} r="8" />)}
          <circle className="keyboard-cursor" cx={keyboardCursor[0] * 1000} cy={keyboardCursor[1] * 1000} r="11" />
        </svg>
        <span className="canvas-hint">Click to place a corner</span>
      </div>
      {!suggestions.length && <><fieldset className="zone-measurements">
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
        {draft.length > 0 && <button className="button button-secondary" type="button" onClick={() => setDraft((points) => points.slice(0, -1))}>Undo point</button>}
        <button className="button button-primary" type="button" onClick={saveZone} disabled={draft.length < 3}>Save zone</button>
        {pending && <button className="button button-quiet" type="button" onClick={() => resetDraft()}>{editingId ? 'Cancel edit' : 'Clear draft'}</button>}
      </div>
      </>}
      {error && <p className="inline-error" role="alert">{error}</p>}
      {zones.length > 0 && (
        <ul className="zone-list" aria-label="Saved zones">
          {zones.map((zone) => (
            <li key={zone.zone_id}>
              <span className="zone-dot" />
              <span>{zone.zone_id}</span>
              <span className="muted">{zone.points.length} corners · {zone.floor_area_m2 == null ? 'Floor area unknown' : `${zone.floor_area_m2} m²`}{zone.expected_direction && ` · ${imageDirections[zone.expected_direction]}`}{zone.capacity != null && ` · Limit ${zone.capacity} people`}</span>
              <button type="button" className="button button-quiet" onClick={() => editZone(zone)}>Edit {zone.zone_id}</button>
              <button type="button" className="icon-button" aria-label={`Remove ${zone.zone_id}`} onClick={() => { if (editingId === zone.zone_id) resetDraft(); onZonesChange(zones.filter((item) => item.zone_id !== zone.zone_id)); }}>×</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function toSvgPoints(points: Array<Array<number | unknown>>): string {
  return points.map((point) => `${Number(point[0]) * 1000},${Number(point[1]) * 1000}`).join(" ");
}
