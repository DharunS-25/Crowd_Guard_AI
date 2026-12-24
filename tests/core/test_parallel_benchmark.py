"""Local generated media only. The spawned workers never need model weights."""
from functools import partial
import os
import sys
import time

import pytest

from scripts.benchmark_parallel import Clip, benchmark, main
from tests.fixtures.synthetic import FakeDetector, Scenario, write_synthetic_video


class CountingDetector(FakeDetector):
    version = "fixture-counter-v1"

    def __init__(self, fail=False):
        super().__init__(Scenario(n_frames=20))
        self.fail = fail

    def track(self, frame):
        if self.fail and self.calls == 3:
            raise RuntimeError("test failure after decoding")
        # Gate the small fixture long enough to observe concurrent processing.
        time.sleep(0.005)
        return super().track(frame)


@pytest.fixture
def recordings(tmp_path):
    return [
        Clip(write_synthetic_video(tmp_path / f"{frames}.mp4", Scenario(n_frames=frames)),
             {"name": "Indoor", "zones": [{"zone_id": "Z",
              "points": [[0, 0], [1, 0], [1, 1], [0, 1]]}]})
        for frames in (20, 30)
    ]


def test_pair_runs_complete_workers_with_independent_tracker_state(tmp_path, recordings):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    report = benchmark(recordings, CountingDetector, scratch=scratch)
    seq, par = report["sequential"], report["parallel"]
    assert not list(scratch.iterdir())
    assert seq["overlap_s"] == 0
    assert par["overlap_s"] >= par["vision_overlap_s"] > 0
    assert report["speedup"] == pytest.approx(seq["wall_s"] / par["wall_s"])
    assert report["matching_outputs"] == [True, True]
    for mode in (seq, par):
        assert mode["fps"] == pytest.approx(50 / mode["wall_s"])
        assert mode["video_s"] == pytest.approx(5)
        assert mode["assessment_to_display_s"] is None
        for job, count in zip(mode["jobs"], (20, 30)):
            assert job["pid"] != os.getpid()
            assert job["detector"] == CountingDetector.version
            assert job["frames"] == job["decoded_output"] == job["calls"] == count
            assert job["windows"] == count // 10
            assert job["timings_s"]["network"] is None
            assert job["timings_s"]["combined_track"] > 0
            assert job["timings_s"]["read"] > 0
            assert job["timings_s"]["draw"] > 0
            assert job["timings_s"]["encoder"] > 0
            assert job["stages_s"]["upload_outputs"] > 0
            assert sum(job["stages_s"].values()) == pytest.approx(job["wall_s"])
    assert len({job["pid"] for job in par["jobs"]}) == 2
    # A fresh stateful fake produces identical first observations in both jobs.
    assert par["jobs"][0]["first_tracks"] == par["jobs"][1]["first_tracks"]


def test_failure_cleans_up_both_workers(tmp_path, recordings):
    with pytest.raises(RuntimeError, match="Benchmark worker failed .*AnalysisFailure"):
        benchmark(recordings, partial(CountingDetector, fail=True),
                  scratch=tmp_path, parallel_first=True)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["20.mp4", "30.mp4"]


def test_duplicate_input_rejected_before_start(tmp_path, recordings):
    with pytest.raises(ValueError, match="distinct"):
        benchmark([recordings[0]] * 2, CountingDetector, scratch=tmp_path)


def test_directml_requires_explicit_adapter_before_reading_inputs(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [
        "benchmark_parallel.py", "a.mp4", "b.mp4", "--zones", "a.json", "b.json",
        "--weights", "model.onnx", "--backend", "directml",
    ])
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code == 2
    assert "Specify --device" in capsys.readouterr().err
