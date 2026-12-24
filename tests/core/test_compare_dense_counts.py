import json
from pathlib import Path

import pytest

from scripts.compare_dense_counts import CLIPS, POLICY, compare, density_tier


def _write(path: Path, payload) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture
def runs(tmp_path):
    truth = tmp_path / "truth.json"
    baseline = tmp_path / "before"
    candidate = tmp_path / "after"
    baseline.mkdir()
    candidate.mkdir()
    by_clip = {}
    zones = [{"zone_id": "stage", "points": [[0, 0], [1, 0], [1, 1]], "floor_area_m2": 2}]
    for clip, (start, end) in CLIPS.items():
        duration = end - start
        simulated = [4] * duration
        simulated[0] = 0
        if clip == "concert":
            simulated[56:60] = [12, 12, 8, 4]
        by_clip[clip] = {"stage": [[count, count, density_tier(count / 2)] for count in simulated]}
        for folder in (baseline, candidate):
            _write(folder / f"{clip}-saved.json", zones)
            counts = simulated.copy()
            if folder == candidate and clip == "concert":
                counts[56:60] = [12, 8, 12, 4]
                counts[90] = 0
            windows = []
            for index, count in enumerate(counts):
                windows.append({
                    "analysis_id": clip, "run_id": folder.name, "camera_id": "cam", "zone_id": "stage",
                    "window": {"index": index, "start_s": index, "end_s": index + 1},
                    "features": {"values": {"people_count_avg": count, "density_people_per_m2": count / 2}},
                    "assessment": {"level": density_tier(count / 2)},
                })
            _write(folder / f"{clip}-results.json", {
                "schema_version": "results.v1", "analysis_id": clip, "run_id": folder.name,
                "source": {"display_name": clip, "size_bytes": 10, "duration_s": duration, "fps": 12, "width": 1600,
                           "height": 900, "codec": "h264", "frame_count": duration * 12},
                "policy": {**POLICY, "sha256": "policy-fixture"},
                "windows": windows,
            })
    _write(truth, by_clip)
    return truth, baseline, candidate


def test_experimental_density_tier_thresholds():
    assert [density_tier(value) for value in [1.999, 2, 3.499, 3.5, 5, 5.001]] == [
        "LOW", "MEDIUM", "MEDIUM", "HIGH", "HIGH", "CRITICAL",
    ]


def test_reports_each_clip_and_concert_split_without_pooling_overlap(runs):
    clips = compare(*runs)["clips"]
    assert clips["quick"]["source_range_s"] == [56, 80]
    quick = clips["quick"]["subsets"]["all"]["candidate"]
    assert quick["tier_matches"] == quick["windows"] == 24
    assert quick["mae_people"] == 0
    assert quick["critical"] == {"tp": 0, "fp": 0, "fn": 0, "precision": None, "recall": None}
    subsets = clips["concert"]["subsets"]
    overlap = subsets["source_56_to_80_s"]["candidate"]
    assert overlap["tier_agreement"] == pytest.approx(22 / 24)
    assert overlap["mae_people"] == pytest.approx(8 / 24)
    assert overlap["signed_bias_people"] == 0
    assert overlap["critical"] == {"tp": 1, "fp": 1, "fn": 1, "precision": 0.5, "recall": 0.5}
    assert overlap["tier_confusion"]["CRITICAL"]["HIGH"] == 1
    assert subsets["source_56_to_80_s"]["zones"]["stage"]["candidate"] == overlap
    assert subsets["rest_of_concert"]["candidate"]["signed_bias_people"] == pytest.approx(-4 / 96)
    assert subsets["all"]["candidate"]["windows"] == 120


@pytest.mark.parametrize("change,pattern", [
    ("geometry", "geometry"),
    ("timeline", "one-second"),
    ("duplicate", "duplicated window"),
    ("source", "Source bytes"),
    ("tier", "density band"),
])
def test_rejects_incomparable_artifacts(runs, change, pattern):
    _, baseline, candidate = runs
    result = candidate / "quick-results.json"
    data = json.loads(result.read_text())
    if change == "geometry":
        saved = candidate / "quick-saved.json"
        zones = json.loads(saved.read_text())
        zones[0]["points"][0] = [0, 0.1]
        _write(saved, zones)
    elif change == "timeline":
        data["windows"][1]["window"]["end_s"] = 3
    elif change == "duplicate":
        data["windows"].append(data["windows"][1])
    elif change == "source":
        for folder, byte in [(baseline, b"a"), (candidate, b"b")]:
            source = folder / "files" / "uploads" / "quick" / "source"
            source.parent.mkdir(parents=True)
            source.write_bytes(byte * 10)
    else:
        data["windows"][1]["assessment"]["level"] = "CRITICAL"
    _write(result, data)
    with pytest.raises(ValueError, match=pattern):
        compare(*runs)
