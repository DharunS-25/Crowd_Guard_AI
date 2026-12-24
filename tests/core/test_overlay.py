"""Overlay manifest and rendering (OV-01..OV-04 at unit level; D-07 containing-window semantics)."""

import numpy as np
from types import SimpleNamespace

from crowdguard.overlay import PALETTE, ManifestIndex, OverlayRenderer, build_overlay_manifest
from crowdguard.processing import pixel_polygon
from crowdguard_contracts.assessment import AssessmentStatus, PolicyRef, ReasonCode, RiskLevel, ZoneRiskAssessment

POLICY = PolicyRef(id="fixture-demo", version="1.0.0")

def test_overlay_labels_show_observed_zone_count_without_changing_risk(monkeypatch):
    import cv2
    texts=[]
    original=cv2.putText
    def record(frame,text,*args,**kwargs):
        texts.append(text)
        return original(frame,text,*args,**kwargs)
    monkeypatch.setattr(cv2,'putText',record)
    frame=np.zeros((200,400,3),dtype=np.uint8)
    renderer=OverlayRenderer(_manifest(),{z:pixel_polygon(p,400,200) for z,p in ZONES.items()})
    renderer.render(frame,frame_index=0,tracks=[SimpleNamespace(x1=10,y1=10,x2=20,y2=20,track_id=1,zone='A')])
    assert any('A' in t and '1 tracked' in t and 'INSUFFICIENT_DATA' in t for t in texts)
    assert any('B' in t and '0 tracked' in t for t in texts)
ZONES = {"A": [(0.05, 0.1), (0.45, 0.1), (0.45, 0.9), (0.05, 0.9)], "B": [(0.55, 0.1), (0.95, 0.1), (0.95, 0.9), (0.55, 0.9)]}


def _a(level, status=AssessmentStatus.DEMONSTRATION):
    reasons = [ReasonCode.WARMUP_INCOMPLETE] if level is RiskLevel.INSUFFICIENT_DATA else [ReasonCode.MODEL_EVIDENCE_SELECTED]
    return ZoneRiskAssessment(level=level, assessment_status=status, reason_codes=reasons, policy=POLICY)


def _manifest():
    # 2 windows of 10 frames, 25 frames total -> frames 20..24 are a tail without a window.
    assessments = {
        ("A", 0): _a(RiskLevel.INSUFFICIENT_DATA), ("A", 1): _a(RiskLevel.HIGH),
        ("B", 0): _a(RiskLevel.INSUFFICIENT_DATA), ("B", 1): _a(RiskLevel.LOW),
    }
    return build_overlay_manifest("an_1", "run_1", fps=10.0, frame_count=25, interval_frames=10, window_count=2,
                                  zone_order=["A", "B"], assessments=assessments, banner_status=AssessmentStatus.DEMONSTRATION)


def test_manifest_covers_every_frame_and_matches_assessments():
    manifest = _manifest()
    index = ManifestIndex(manifest)
    for zone in ("A", "B"):
        covered = sorted(f for e in manifest.entries if e.zone_id == zone for f in range(e.frame_start, e.frame_end + 1))
        assert covered == list(range(25))
    assert index.entry("A", 10).level is RiskLevel.HIGH and index.entry("A", 10).window_index == 1
    assert index.entry("B", 19).level is RiskLevel.LOW


def test_window_boundaries_have_no_off_by_one():
    index = ManifestIndex(_manifest())
    assert index.entry("A", 9).window_index == 0  # last frame of window 0 (t = 0.9 s)
    assert index.entry("A", 10).window_index == 1  # first frame of window 1 (t = 1.0 s)


def test_tail_frames_render_unknown():
    entry = ManifestIndex(_manifest()).entry("A", 22)
    assert entry.window_index is None
    assert entry.level is RiskLevel.INSUFFICIENT_DATA
    assert entry.palette_token == "risk-unknown"


def _blend(token, base=(90, 90, 90), alpha=0.35):
    color = np.array(PALETTE[token], dtype=float)
    return alpha * color + (1 - alpha) * np.array(base, dtype=float)


def test_rendered_interior_pixel_matches_palette_and_high_is_never_low():
    frame = np.full((200, 400, 3), 90, dtype=np.uint8)
    polygons = {z: pixel_polygon(p, 400, 200) for z, p in ZONES.items()}
    renderer = OverlayRenderer(_manifest(), polygons)
    out = renderer.render(frame, frame_index=12, tracks=[])
    a_px, b_px = out[100, 100].astype(float), out[100, 300].astype(float)  # interior samples away from labels
    assert np.linalg.norm(a_px - _blend("risk-high")) < 12
    assert np.linalg.norm(a_px - _blend("risk-low")) > 40
    assert np.linalg.norm(b_px - _blend("risk-low")) < 12


def test_banner_is_always_drawn():
    frame = np.full((200, 400, 3), 90, dtype=np.uint8)
    polygons = {z: pixel_polygon(p, 400, 200) for z, p in ZONES.items()}
    out = OverlayRenderer(_manifest(), polygons).render(frame, frame_index=22, tracks=[])
    assert not np.array_equal(out[0:16, :], frame[0:16, :])  # banner strip at the top


def test_zone_fill_matches_original_opencv_rounding_and_hatching():
    import cv2
    from crowdguard.overlay import _shade_zone

    rng = np.random.default_rng(6)
    for shape in ((1, 1), (7, 19), (43, 287)):
        h, w = shape
        image = rng.integers(0, 256, (h + 2, w + 8, 3), dtype=np.uint8)
        mask = rng.integers(0, 2, shape, dtype=np.uint8) * 255
        hatch = (mask != 0) & (np.indices(shape).sum(axis=0) % 3 == 0)
        for token, color in PALETTE.items():
            unknown = token == "risk-unknown"
            for alpha in (0, .35, .5, 1):
                expected, actual = image.copy(), image.copy()
                view = expected[1:-1, 3:3+w]
                if alpha:
                    layer = np.full_like(view, color)
                    cv2.copyTo(cv2.addWeighted(view, 1 - alpha, layer, alpha, 0), mask, view)
                if unknown:
                    view[hatch] = (.6 * view[hatch] + .4 * np.asarray(color)).astype(np.uint8)
                _shade_zone(actual[1:-1, 3:3+w], mask, hatch, color, alpha, unknown)
                np.testing.assert_array_equal(actual, expected)


def test_unknown_fill_reuses_color_buffer_for_hatching(monkeypatch):
    import cv2
    from crowdguard.overlay import _shade_zone

    buffers = []
    blend, lookup = cv2.addWeighted, cv2.LUT

    def observe_blend(region, weight, layer, *args):
        buffers.append(layer)
        return blend(region, weight, layer, *args)

    def observe_lookup(region, lut, *, dst):
        result = lookup(region, lut, dst=dst)
        assert result is dst is buffers[0]
        return result

    monkeypatch.setattr(cv2, "addWeighted", observe_blend)
    monkeypatch.setattr(cv2, "LUT", observe_lookup)
    region = np.zeros((1080, 1160, 3), dtype=np.uint8)
    mask = np.full(region.shape[:2], 255, dtype=np.uint8)
    _shade_zone(region, mask, mask != 0, PALETTE["risk-unknown"], .35, True)
    assert len(buffers) == 1 and np.all(region == 78)


def test_overlay_survives_shape_and_risk_changes_without_retaining_frames():
    import weakref
    polygons = {z: pixel_polygon(p, 400, 200) for z, p in ZONES.items()}
    renderer = OverlayRenderer(_manifest(), polygons)
    for width, index in [(401, 2), (401, 12), (400, 22), (399, 14)]:
        frame = np.full((200, width, 3), 90, dtype=np.uint8)
        reference = weakref.ref(frame)
        rendered = renderer.render(frame, frame_index=index)
        np.testing.assert_array_equal(rendered, OverlayRenderer(_manifest(), polygons).render(frame, frame_index=index))
        assert np.all(frame == 90)
        del frame
        assert reference() is None
