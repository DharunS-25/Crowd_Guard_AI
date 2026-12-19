from pathlib import Path

import cv2
import pytest

from crowdguard_worker.probe import MediaProbeError, ProbeSettings, probe_video
from tests.fixtures.synthetic import Scenario, write_synthetic_video


def test_probe_fully_decodes_video_and_returns_a_preview(tmp_path):
    video = write_synthetic_video(tmp_path / "sample.mp4", Scenario(n_frames=12, fps=10.0))
    result = probe_video(video, ProbeSettings(max_duration_s=5, max_width=640, max_height=480))

    assert result.container == "mp4"
    assert result.codec == "fmp4"
    assert result.fps == 10.0
    assert result.frame_count == 12
    assert result.duration_s == pytest.approx(1.2, abs=0.11)
    assert result.preview_frame.shape == (240, 320, 3)


def test_probe_decodes_all_frames_but_only_materializes_preview(monkeypatch, tmp_path):
    video = write_synthetic_video(tmp_path / "preview.mp4", Scenario(n_frames=12, fps=10.0))
    original = cv2.VideoCapture
    baseline = original(str(video))
    _, expected = baseline.read()
    baseline.release()
    calls = {"grab": 0, "retrieve": 0}

    class CountingCapture:
        def __init__(self, path):
            self.capture = original(path)

        def grab(self):
            calls["grab"] += 1
            return self.capture.grab()

        def retrieve(self):
            calls["retrieve"] += 1
            return self.capture.retrieve()

        def read(self):
            pytest.fail("Full image conversion is only needed for the preview")

        def __getattr__(self, name):
            return getattr(self.capture, name)

    monkeypatch.setattr("crowdguard_worker.probe.cv2.VideoCapture", CountingCapture)
    result = probe_video(video)
    assert result.frame_count == 12
    assert calls == {"grab": 13, "retrieve": 1}
    assert (result.preview_frame == expected).all()


def test_probe_reports_bounded_progress_until_scan_finishes(monkeypatch, tmp_path):
    video = write_synthetic_video(tmp_path / "progress.mp4", Scenario(n_frames=12, fps=10.0))
    ticks = iter(range(100))
    monkeypatch.setattr("crowdguard_worker.probe.time.monotonic", lambda: next(ticks))
    updates = []
    result = probe_video(video, progress=lambda done, limit: updates.append((done, limit)))
    assert updates[0] == (0, 6000)
    assert updates[-1] == (result.frame_count, 6000)
    assert 2 < len(updates) < result.frame_count


def test_probe_rejects_corrupt_media_and_excess_duration(tmp_path):
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"not a video")
    with pytest.raises(MediaProbeError) as error:
        probe_video(corrupt, ProbeSettings())
    assert error.value.code == "UPLOAD_REJECTED_CORRUPT"

    long_video = write_synthetic_video(tmp_path / "long.mp4", Scenario(n_frames=20, fps=10.0))
    with pytest.raises(MediaProbeError) as error:
        probe_video(long_video, ProbeSettings(max_duration_s=1))
    assert error.value.code == "UPLOAD_REJECTED_DURATION"


def test_probe_enforces_resolution_without_trusting_filename(tmp_path):
    video = write_synthetic_video(tmp_path / "misleading.avi", Scenario(n_frames=5, width=320, height=240, fps=5))
    with pytest.raises(MediaProbeError) as error:
        probe_video(video, ProbeSettings(max_width=100, max_height=100))
    assert error.value.code == "UPLOAD_REJECTED_RESOLUTION"


def test_probe_accepts_portrait_video_within_long_and_short_edge_limits(tmp_path):
    video = write_synthetic_video(tmp_path / "portrait.mp4", Scenario(n_frames=5, width=320, height=640, fps=5))

    result = probe_video(video, ProbeSettings(max_width=640, max_height=360))

    assert (result.width, result.height) == (320, 640)


def test_probe_ignores_mp4_frame_count_offset_when_full_decode_is_clean(monkeypatch, tmp_path):
    video = write_synthetic_video(tmp_path / "start-offset.mp4", Scenario(n_frames=12, fps=10.0))
    original_video_capture = cv2.VideoCapture

    class OffsetFrameCountCapture:
        """Model MP4 metadata that includes a presentation start-time offset."""

        def __init__(self, path):
            self.capture = original_video_capture(path)

        def get(self, property_id):
            value = self.capture.get(property_id)
            if property_id == cv2.CAP_PROP_FRAME_COUNT:
                return value + 5
            return value

        def __getattr__(self, name):
            return getattr(self.capture, name)

    monkeypatch.setattr("crowdguard_worker.probe.cv2.VideoCapture", OffsetFrameCountCapture)

    result = probe_video(video, ProbeSettings(max_duration_s=1.2, max_width=640, max_height=480))

    assert result.frame_count == 12
    assert result.duration_s == pytest.approx(1.2, abs=0.11)
