"""Frame-aligned risk overlays and the manifest that describes their contents.

The manifest is the source of truth for rendered zone colors. Every decoded
frame has one entry per configured zone; incomplete tail windows are explicitly
represented as ``INSUFFICIENT_DATA``.
"""

from __future__ import annotations

from bisect import bisect_right
from typing import Dict, Mapping, Optional, Sequence, Tuple

import cv2
import numpy as np

from crowdguard_contracts.assessment import AssessmentStatus, RiskLevel, ZoneRiskAssessment
from crowdguard_contracts.results import OverlayManifest, OverlayManifestEntry


# OpenCV uses BGR channel order. Tokens are stable manifest values; changing
# these colors is a rendering change and does not change the underlying risk.
PALETTE: Dict[str, Tuple[int, int, int]] = {
    "risk-low": (72, 170, 82),
    "risk-medium": (0, 174, 239),
    "risk-high": (48, 48, 220),
    "risk-caution": (15, 220, 235),
    "risk-high-orange": (24, 140, 243),
    "risk-critical": (45, 40, 220),
    "risk-unknown": (128, 128, 128),
}

_LEVEL_TOKENS = {
    RiskLevel.LOW: "risk-low",
    RiskLevel.MEDIUM: "risk-medium",
    RiskLevel.HIGH: "risk-high",
    RiskLevel.CRITICAL: "risk-critical",
    RiskLevel.INSUFFICIENT_DATA: "risk-unknown",
}


def build_overlay_manifest(
    analysis_id: str,
    run_id: str,
    *,
    fps: float,
    frame_count: int,
    interval_frames: int,
    window_count: int,
    zone_order: Sequence[str],
    assessments: Mapping[Tuple[str, int], object],
    banner_status: AssessmentStatus,
    four_tiers: bool = False,
) -> OverlayManifest:
    """Build inclusive frame ranges using the window that contains each frame.

    ``assessments`` may contain a ``ZoneRiskAssessment`` directly or a policy
    decision/result object exposing it as ``.assessment``. Missing windows and
    the incomplete video tail are marked unknown instead of inheriting a prior
    severity.
    """

    if fps <= 0 or frame_count < 0 or interval_frames <= 0 or window_count < 0:
        raise ValueError("fps and interval_frames must be positive; counts cannot be negative")
    expected_windows = (frame_count + interval_frames - 1) // interval_frames
    if window_count > expected_windows:
        raise ValueError("window_count cannot exceed the frame ranges in the video")

    tokens = dict(_LEVEL_TOKENS)
    if four_tiers:
        tokens.update({RiskLevel.MEDIUM: "risk-caution", RiskLevel.HIGH: "risk-high-orange"})
    entries = []
    for zone_id in zone_order:
        for window_index in range(window_count):
            frame_start = window_index * interval_frames
            frame_end = min(frame_count, frame_start + interval_frames) - 1
            if frame_start >= frame_count:
                break
            assessment = _assessment_from(assessments.get((zone_id, window_index)))
            if assessment is None:
                level = RiskLevel.INSUFFICIENT_DATA
                status = banner_status
            else:
                level = assessment.level
                status = assessment.assessment_status
            entries.append(
                OverlayManifestEntry(
                    zone_id=zone_id,
                    frame_start=frame_start,
                    frame_end=frame_end,
                    window_index=window_index,
                    level=level,
                    assessment_status=status,
                    palette_token=tokens[level],
                )
            )

        tail_start = min(window_count * interval_frames, frame_count)
        if tail_start < frame_count:
            entries.append(
                OverlayManifestEntry(
                    zone_id=zone_id,
                    frame_start=tail_start,
                    frame_end=frame_count - 1,
                    window_index=None,
                    level=RiskLevel.INSUFFICIENT_DATA,
                    assessment_status=banner_status,
                    palette_token="risk-unknown",
                )
            )

    return OverlayManifest(
        analysis_id=analysis_id,
        run_id=run_id,
        fps=fps,
        frame_count=frame_count,
        entries=entries,
    )


def _assessment_from(value: object) -> Optional[ZoneRiskAssessment]:
    if isinstance(value, ZoneRiskAssessment):
        return value
    candidate = getattr(value, "assessment", None)
    return candidate if isinstance(candidate, ZoneRiskAssessment) else None


class ManifestIndex:
    """Fast lookup of the manifest entry for one zone and decoded frame."""

    def __init__(self, manifest: OverlayManifest):
        self.manifest = manifest
        by_zone: Dict[str, list[OverlayManifestEntry]] = {}
        for entry in manifest.entries:
            if entry.frame_end >= manifest.frame_count:
                raise ValueError("overlay entry extends beyond the video")
            if entry.frame_start > entry.frame_end:
                raise ValueError("overlay entry has an empty frame range")
            by_zone.setdefault(entry.zone_id, []).append(entry)
        self._by_zone = {
            zone_id: sorted(entries, key=lambda entry: entry.frame_start)
            for zone_id, entries in by_zone.items()
        }
        self._starts = {zone: [item.frame_start for item in items] for zone, items in self._by_zone.items()}

    def entry(self, zone_id: str, frame_index: int) -> OverlayManifestEntry:
        if frame_index < 0 or frame_index >= self.manifest.frame_count:
            raise IndexError("frame_index is outside the overlay manifest")
        pos = bisect_right(self._starts.get(zone_id, ()), frame_index) - 1
        if pos >= 0:
            entry = self._by_zone[zone_id][pos]
            if frame_index <= entry.frame_end:
                return entry
        raise KeyError(f"no overlay manifest entry for zone {zone_id!r}, frame {frame_index}")


def _shade_zone(region, mask, hatch, color, alpha, unknown):
    """Blend one polygon in place, preserving the original two rounding steps."""
    layer = None
    if alpha:
        # OpenCV fills a packed BGR buffer without NumPy's per-pixel
        # broadcasting. A separate blend destination preserves OpenCV
        # rounding at the end of odd-width rows.
        layer = np.empty_like(region, order="C")
        height, width = region.shape[:2]
        cv2.rectangle(layer, (0, 0), (width - 1, height - 1), color, cv2.FILLED)
        blended = cv2.addWeighted(region, 1.0 - alpha, layer, alpha, 0.0)
        cv2.copyTo(blended, mask, region)
    if unknown:
        # Hatching truncates instead of rounding. Calculate that transform
        # for the 256 input values rather than gathering every masked pixel.
        if region.dtype == np.uint8:
            lut = (0.6 * np.arange(256)[:, None] + 0.4 * np.asarray(color)).astype(np.uint8)
            # The color buffer can be reused after blending. With alpha zero
            # OpenCV allocates the only scratch buffer for this zone.
            shaded = cv2.LUT(region, lut.reshape(256, 1, 3), dst=layer)
            cv2.copyTo(shaded, hatch.view(np.uint8), region)
        else:
            region[hatch] = (0.6 * region[hatch] + 0.4 * np.asarray(color)).astype(np.uint8)


class OverlayRenderer:
    """Draw the zone assessment, tracks, and always-visible status banner."""

    def __init__(
        self,
        manifest: OverlayManifest,
        polygons: Mapping[str, np.ndarray],
        *,
        alpha: float = 0.35,
        measurements: Optional[Mapping[Tuple[str, int], Mapping[str, object]]] = None,
    ):
        if not 0.0 <= alpha <= 1.0:
            raise ValueError("alpha must be between 0 and 1")
        self.manifest = manifest
        self.index = ManifestIndex(manifest)
        self.polygons = {zone_id: np.asarray(points, dtype=np.int32) for zone_id, points in polygons.items()}
        self.alpha = alpha
        self.measurements = measurements or {}
        self._mask_shape = None
        self._masks = {}

    def _prepare_masks(self, shape):
        if shape == self._mask_shape:
            return
        height, width = shape
        hatch = np.zeros(shape, dtype=np.uint8)
        for offset in range(-height, width, 18):
            cv2.line(hatch, (offset, 0), (offset + height, height), 255, 1, cv2.LINE_AA)
        masks = {}
        for zone_id, polygon in self.polygons.items():
            x, y, w, h = cv2.boundingRect(polygon)
            left, top = max(0, x), max(0, y)
            right, bottom = min(width, x + w), min(height, y + h)
            if right <= left or bottom <= top:
                continue
            roi = np.s_[top:bottom, left:right]
            mask = np.zeros((bottom - top, right - left), dtype=np.uint8)
            cv2.fillPoly(mask, [polygon - np.array([left, top], dtype=np.int32)], 255)
            masks[zone_id] = (roi, mask, (mask != 0) & (hatch[roi] != 0))
        self._masks, self._mask_shape = masks, shape

    def render(self, frame: np.ndarray, *, frame_index: int, tracks: Sequence[object] = ()) -> np.ndarray:
        """Return an annotated copy of ``frame`` for a zero-based frame index."""

        if frame.ndim != 3 or frame.shape[2] != 3:
            raise ValueError("overlay frames must have shape (height, width, 3)")
        out = frame.copy()
        self._prepare_masks(frame.shape[:2])

        entries = {zone: self.index.entry(zone, frame_index) for zone in self.polygons}
        for zone_id, polygon in self.polygons.items():
            entry = entries[zone_id]
            color = PALETTE[entry.palette_token]
            if zone_id in self._masks:
                roi, mask, hatch = self._masks[zone_id]
                _shade_zone(out[roi], mask, hatch, color, self.alpha, entry.level is RiskLevel.INSUFFICIENT_DATA)
            cv2.polylines(out, [polygon], isClosed=True, color=color, thickness=2, lineType=cv2.LINE_AA)

        self._draw_tracks(out, tracks, entries)
        for i, (zone_id, polygon) in enumerate(self.polygons.items()):
            entry = entries[zone_id]
            count = len({getattr(t, 'track_id', None) for t in tracks if getattr(t, 'zone', None) == zone_id})
            # Draw after all fills so neighboring polygons cannot obscure labels.
            line_height = max(22, int(frame.shape[0] * .03))
            anchor = np.array([[5, 29 + i * line_height]], dtype=np.int32)
            values = self.measurements.get((zone_id, entry.window_index), {})
            self._draw_zone_label(out, anchor, zone_id, entry, count, values.get("density_people_per_m2"))
            px, py = polygon[0]
            cv2.putText(out, zone_id, (int(px) + 5, min(frame.shape[0] - 5, int(py) + 25)), cv2.FONT_HERSHEY_SIMPLEX, max(.4, frame.shape[1]/2400), (255,255,255), 2, cv2.LINE_AA)
        densities = [
            self.measurements.get((zone, entry.window_index), {}).get("density_people_per_m2")
            for zone, entry in entries.items()
        ]
        max_density = max((d for d in densities if isinstance(d, (int, float))), default=None)
        self._draw_banner(out, frame_index, len({t.track_id for t in tracks}), max_density)
        if self.measurements and entries and frame.shape[1] >= 640 and frame.shape[0] >= 320:
            self._draw_metrics(out, entries)
        return out

    @staticmethod
    def _draw_zone_label(frame, polygon, zone_id, entry, count, density) -> None:
        height, width = frame.shape[:2]
        x, y = polygon[0]
        x = int(np.clip(x, 0, max(0, width - 1)))
        y = int(np.clip(y, 0, max(0, height - 1)))
        label = "CAUTION" if entry.palette_token == "risk-caution" else entry.level.value
        text = f"{zone_id}: {count} tracked | {label}"
        if density is not None:
            text += f" | {density:.2f} p/m2"
        scale = max(.48, min(1.1, width / 1800))
        measured = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)[0][0]
        if measured > width - 16:
            scale *= (width - 16) / measured
        (tw, th), baseline = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
        x = max(0, min(x + 4, width - tw - 12))
        y = max(th + 5, min(height - baseline - 5, y + th + 8))
        cv2.rectangle(frame, (x, y - th - 4), (min(width - 1, x + tw + 8), y + baseline + 3), (28,28,28), -1)
        cv2.putText(frame, text, (x + 3, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (255,255,255), 1, cv2.LINE_AA)

    @staticmethod
    def _draw_tracks(frame, tracks, entries) -> None:
        for track in tracks:
            x1 = int(getattr(track, "x1"))
            y1 = int(getattr(track, "y1"))
            x2 = int(getattr(track, "x2"))
            y2 = int(getattr(track, "y2"))
            track_id = getattr(track, "track_id", "?")
            entry = entries.get(getattr(track, "zone", None))
            color = PALETTE[entry.palette_token] if entry else (195, 195, 195)
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 1, cv2.LINE_AA)
            cv2.putText(frame, f"ID {track_id}", (x1, max(12, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1, cv2.LINE_AA)

    def _draw_metrics(self, frame, entries):
        # Summarize one zone at a time without blending measurements across zones.
        rank = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
        zone = max(entries, key=lambda key: rank.get(entries[key].level.value, -1))
        values = self.measurements.get((zone, entries[zone].window_index), {})
        metrics = (("Accumulation", "accumulation_people_per_s", "p/s"),
                   ("Speed", "mean_speed_px_per_s", "px/s"),
                   ("Velocity variance", "velocity_variance_px2_per_s2", "px2/s2"),
                   ("Counter-flow", "counterflow_fraction", "fraction"),
                   ("Cross-flow", "crossflow_fraction", "fraction"),
                   ("Static duration", "static_duration_s", "s"))
        lines = [f"Zone {zone} | temporal features"]
        for label, key, unit in metrics:
            value = values.get(key)
            reading = f"{value:.2f} {unit}" if isinstance(value, (int, float)) else "unavailable"
            lines.append(f"{label}: {reading}")
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale = min(.72, max(.40, frame.shape[1] / 2400))
        step = round(35 * scale)
        panel_width = max(cv2.getTextSize(line, font, scale, 1)[0][0] for line in lines) + 12
        left = max(0, frame.shape[1] - panel_width)
        cv2.rectangle(frame, (left, 30), (frame.shape[1]-1, 36 + step * len(lines)), (30,30,30), -1)
        for i, line in enumerate(lines, 1):
            cv2.putText(frame, line, (left + 5, 30 + i * step), font, scale, (240,240,240), 1, cv2.LINE_AA)

    def _draw_banner(self, frame: np.ndarray, frame_index: int, count: int, max_density) -> None:
        status = self._banner_status(frame_index)
        height, width = frame.shape[:2]
        band_height = min(28, height)
        cv2.rectangle(frame, (0, 0), (width - 1, band_height - 1), (28, 28, 28), thickness=-1)
        label = f"CrowdGuard | {status.value} | {count} tracked | {frame_index/self.manifest.fps:.1f}s"
        if max_density is not None and width >= 640:
            label += f" | Peak zone mean {max_density:.2f} p/m2"
        cv2.putText(frame, label, (8, min(20, band_height - 2)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 1, cv2.LINE_AA)

    def _banner_status(self, frame_index: int) -> AssessmentStatus:
        statuses = [
            self.index.entry(zone_id, frame_index).assessment_status
            for zone_id in self.polygons
        ]
        if not statuses:
            return AssessmentStatus.EXPERIMENTAL
        order = {
            AssessmentStatus.DEMONSTRATION: 0,
            AssessmentStatus.EXPERIMENTAL: 1,
            AssessmentStatus.VALIDATED_FOR_PILOT: 2,
        }
        return min(statuses, key=order.__getitem__)
