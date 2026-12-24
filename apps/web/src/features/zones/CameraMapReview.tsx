import { useState } from "react";
import type { ZoneConfigResponse } from "../../api";
import { imageDirections } from "./suggestions";

export function CameraMapReview({ config, previewLoaded, onApply, onCancel }: {
  config: ZoneConfigResponse;
  previewLoaded: boolean;
  onApply: () => void;
  onCancel: () => void;
}) {
  const [viewReviewed, setViewReviewed] = useState(false);
  const [metadataReviewed, setMetadataReviewed] = useState(false);

  return <section className="camera-map-review" aria-label="Review saved camera map">
    <h3>Review saved map for {config.camera_id}</h3>
    <p>Compare the draft outlines with the frame and check the values against current venue records.</p>
    <ul className="camera-map-values">
      {config.zones.map(zone => <li key={zone.zone_id}>
        <strong>{zone.zone_id}</strong>
        <span>{zone.floor_area_m2 == null ? "Area unspecified" : `Area · ${zone.floor_area_m2} m² · ${zone.area_source}`}</span>
        <span>{zone.capacity == null ? "Limit unspecified" : `Limit · ${zone.capacity} people · ${zone.capacity_source}`}</span>
        <span>{zone.expected_direction ? `Direction · ${imageDirections[zone.expected_direction]}` : "Direction unspecified"}</span>
      </li>)}
    </ul>
    <label><input type="checkbox" checked={viewReviewed} onChange={event => setViewReviewed(event.target.checked)} />
      The camera view and zone boundaries still match.</label>
    <label><input type="checkbox" checked={metadataReviewed} onChange={event => setMetadataReviewed(event.target.checked)} />
      I checked the floor areas, limits, sources and directions for this recording.</label>
    <div className="zone-mode-options">
      <button type="button" className="button button-primary" disabled={!previewLoaded || !viewReviewed || !metadataReviewed} onClick={onApply}>Use reviewed zones</button>
      <button type="button" className="button button-secondary" onClick={onCancel}>Discard saved map preview</button>
    </div>
  </section>;
}
