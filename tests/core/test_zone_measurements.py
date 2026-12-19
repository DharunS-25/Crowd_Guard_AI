import cv2
import numpy as np
import pytest

from crowdguard.processing import AnalysisInput, TrackedBox, ZoneSpec, process_video


FULL = [(0, 0), (1, 0), (1, 1), (0, 1)]


def measure(frames, *, fps=2, zones=None, interval_s=1):
    class Capture:
        def __init__(self):
            self.frames = iter(frames)

        def isOpened(self):
            return True

        def get(self, prop):
            return {cv2.CAP_PROP_FPS: fps, cv2.CAP_PROP_FRAME_WIDTH: 100,
                    cv2.CAP_PROP_FRAME_HEIGHT: 100, cv2.CAP_PROP_FRAME_COUNT: len(frames)}[prop]

        def read(self):
            return (False, None) if next(self.frames, None) is None else (True, np.zeros((100, 100, 3), np.uint8))

        def release(self):
            pass

    class Detector:
        def __init__(self):
            self.observations = iter(frames)

        def track(self, frame):
            return [TrackedBox(x - 1, y - 2, x + 1, y, key, 1)
                    for key, (x, y) in next(self.observations).items()]

    request = AnalysisInput("clip", zones or [ZoneSpec("A", FULL)], interval_s=interval_s,
                            fps_fallback=2, extended_features=True)
    return process_video(request, Detector(), open_capture=lambda src: Capture())


def test_crossing_streams_have_measured_density_speed_and_vector_variance():
    zone = ZoneSpec("A", FULL, floor_area_m2=2, area_source="Measured plan", expected_direction="E")
    frames = [{1: (20 + t * 4, 20), 2: (40 - t * 4, 40), 3: (60, 60 - t * 4)}
              for t in range(2)]
    result = measure(frames, zones=[zone])
    window, = result.windows
    assert window.feature_schema.ref == "zone_window_features@2.0.0"
    assert list(window.values) == window.feature_schema.columns
    values = window.values
    assert values["density_people_per_m2"] == 1.5
    assert values["mean_speed_px_per_s"] == 8
    assert result.legacy_rows[0]["mean_speed_px_per_s"] == 4
    assert values["velocity_variance_px2_per_s2"] == pytest.approx(64 - 64 / 9)
    assert values["counterflow_fraction"] == pytest.approx(1 / 3)
    assert values["crossflow_fraction"] == pytest.approx(1 / 3)
    assert values["static_duration_s"] == 0
    assert values["speed_change_px_per_s"] is None


def test_temporal_deltas_use_real_elapsed_time_and_observed_mean_speed():
    frames = [{1: (10, 20)}, {1: (14, 20), 2: (60, 60)},
              {1: (14, 20), 2: (60, 60)}, {1: (14, 20)}]
    first, second = [w.values for w in measure(frames).windows]
    assert first["accumulation_people_per_s"] == 2
    assert second["accumulation_people_per_s"] == -1
    assert second["speed_change_px_per_s"] == -8
    assert first["density_people_per_m2"] is None
    assert first["counterflow_fraction"] is None


def test_static_streak_carries_across_windows_and_breaks_on_missing_observation():
    frames = [{1: (20, 20)}] * 4 + [{}, {1: (20, 20)}] + [{1: (20, 20)}] * 2
    a, b, gap, d = [w.values for w in measure(frames).windows]
    assert a["static_duration_s"] == 0.5
    assert b["static_duration_s"] == 1.5
    assert gap["static_duration_s"] is None
    assert gap["mean_speed_px_per_s"] is None
    assert d["static_duration_s"] == 1
    assert d["speed_change_px_per_s"] is None
    assert d["velocity_variance_px2_per_s2"] is None


def test_zone_transition_cannot_supply_a_motion_sample():
    zones = [ZoneSpec("L", [(0, 0), (0.5, 0), (0.5, 1), (0, 1)]),
             ZoneSpec("R", [(0.5, 0), (1, 0), (1, 1), (0.5, 1)])]
    for w in measure([{1: (20, 20)}, {1: (60, 20)}], zones=zones).windows:
        assert w.values["mean_speed_px_per_s"] is None
        assert w.values["static_duration_s"] is None


def test_direction_fractions_exclude_jitter_at_the_static_tolerance():
    zone = ZoneSpec("A", FULL, expected_direction="W")
    frames = [{1: (30, 40), 2: (50, 60)}, {1: (31, 40), 2: (48, 60)}]
    window, = measure(frames, zones=[zone]).windows
    assert window.values["counterflow_fraction"] == 0
    assert window.values["crossflow_fraction"] == 0
    assert window.values["mean_speed_px_per_s"] == 3


def test_one_frame_window_needs_a_prior_observed_count_for_accumulation():
    first, second = measure([{}, {1: (20, 20)}], interval_s=0.5).windows
    assert first.values["accumulation_people_per_s"] is None
    assert second.values["accumulation_people_per_s"] == 2


def test_fps_fallback_keeps_observed_counts_but_withholds_time_based_measurements():
    window, = measure([{1: (20, 20)}, {1: (24, 20)}], fps=0).windows
    assert window.values["people_count_avg"] == 1
    assert "FPS_FALLBACK_USED" in window.data_quality.warnings
    for key in ("mean_speed_px_per_s", "accumulation_people_per_s", "static_duration_s"):
        assert window.values[key] is None


@pytest.mark.parametrize("fields", [
    {"floor_area_m2": 2}, {"area_source": "Plan"},
    {"floor_area_m2": -2, "area_source": "Plan"}, {"expected_direction": "UP"},
])
def test_invalid_calibration_rejected(fields):
    with pytest.raises(ValueError):
        ZoneSpec("A", FULL, **fields)
