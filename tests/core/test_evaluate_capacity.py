"""Synthetic capacity.v1 recordings. No detector, credentials or media required."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.evaluate_capacity import evaluate


def recording(counts, warnings=None, *, name="a", run="one", camera="cam", zone="door"):
    schema = dict(id="test", version="1", columns=["people_count_end", "configured_capacity"])
    policy = dict(id="demo", version="1", assessment_status="DEMONSTRATION")
    windows = []
    for i, count in enumerate(counts):
        outlook = {"version": "capacity.v1", "state": "at_limit" if count >= 10 else "no_projection"}
        if i in (warnings or {}):
            outlook.update(state="approaching", horizon_s=warnings[i], eta_s=1)
        windows.append(dict(
            analysis_id=name, run_id=run, camera_id=camera, zone_id=zone,
            window=dict(index=i, start_s=i, end_s=i+1),
            features=dict(schema_id="test", schema_version="1",
                          values=dict(people_count_end=count, configured_capacity=10)),
            data_quality=dict(state="OK", frames_expected=10, frames_decoded=10),
            assessment=dict(level="LOW", assessment_status="DEMONSTRATION",
                            policy=dict(id="demo", version="1")),
            capacity_outlook=outlook,
        ))
    return dict(schema_version="results.v1", analysis_id=name, run_id=run, windows=windows,
                source=dict(display_name="private-name.mp4", size_bytes=10),
                zone_config=dict(id="z", version=1, sha256="abc"), feature_schema=schema,
                models=[], policy=dict(**policy, sha256="abc"))


def test_timely_false_missed_and_incomplete_have_distinct_denominators():
    doc = recording([7, 8, 10, 11, 7, 8, 8, 10, 8], {0: 2, 4: 2, 8: 2})
    doc["windows"].reverse()
    report = evaluate([doc])
    total = report["totals"]
    assert total["crossings"] == 2 and total["covered"] == total["missed"] == 1
    assert total["coverage"] == 0.5 and total["median_lead_s"] == 2
    assert total["warnings"] == 3
    assert total["false_warnings"] == total["incomplete_warnings"] == 1
    zone = report["runs"][0]["zones"][0]
    assert zone["missed_at_s"] == [8]
    assert [w["outcome"] for w in zone["events"]] == ["hit", "false", "incomplete"]


def test_overlapping_warnings_do_not_cover_a_second_crossing():
    total = evaluate([recording([5, 7, 9, 10, 8, 12], {0: 5, 1: 4, 2: 3})])["totals"]
    assert total["covered"] == 1 and total["missed"] == 1
    assert total["duplicate_warnings"] == 2 and total["median_lead_s"] == 3
    assert total["false_warnings"] == total["incomplete_warnings"] == 0


def test_expired_warning_does_not_steal_a_later_match():
    total = evaluate([recording([6, 8, 9, 12], {0: 2, 1: 2})])["totals"]
    assert total["covered"] == total["false_warnings"] == 1
    assert total["duplicate_warnings"] == 0 and total["median_lead_s"] == 2


def test_video_seconds_and_an_unobserved_deadline():
    doc = recording([6, 8, 9, 10], {0: 1.25, 1: 1})
    for row in doc["windows"]:
        row["window"]["start_s"] /= 2
        row["window"]["end_s"] /= 2
    total = evaluate([doc])["totals"]
    assert total["incomplete_warnings"] == 1 and total["false_warnings"] == 0
    assert total["covered"] == 1 and total["median_lead_s"] == 1.0


def test_weighted_totals_and_separate_starts_after_a_gap():
    first = recording([10, 9, 10, 9, 10], name="first")
    second = recording([7, 10, 9, 10], {0: 1}, name="second")
    second["windows"][2]["capacity_outlook"] = {"state": "unreliable"}
    report = evaluate([first, second])
    assert [r["totals"]["coverage"] for r in report["runs"]] == [0.0, 1.0]
    assert report["totals"]["coverage"] == pytest.approx(1 / 3)
    assert report["totals"]["restart_at_or_above"] == 1
    assert report["totals"]["initial_at_or_above"] == 1


@pytest.mark.parametrize("issue", ["time", "index", "limit", "dropped", "missing", "invalid",
                                   "unknown", "no_detection", "fractional"])
def test_unusable_reading_or_discontinuity_breaks_followup(issue):
    doc = recording([8, 9, 10], {0: 2})
    row = doc["windows"][1]
    if issue == "time":
        row["window"]["start_s"] += 0.1
    elif issue == "index":
        del doc["windows"][1]
    elif issue == "limit":
        row["features"]["values"]["configured_capacity"] = 11
    elif issue == "dropped":
        row["data_quality"]["frames_decoded"] = 8
    elif issue == "missing":
        row["features"]["values"]["configured_capacity"] = None
    elif issue == "invalid":
        row["data_quality"]["state"] = "DEGRADED"
    elif issue == "unknown":
        del row["capacity_outlook"]
    elif issue == "no_detection":
        row["data_quality"]["warnings"] = ["NO_DETECTIONS"]
    else:
        row["features"]["values"]["people_count_end"] = 9.5
    total = evaluate([doc])["totals"]
    assert total["incomplete_warnings"] == 1
    assert total["false_warnings"] == total["covered"] == 0
    assert total["median_lead_s"] is None
    # A gap before a new below-limit reading still allows a subsequent observed crossing.
    assert total["crossings"] == int(issue == "time")


def test_missing_limits_and_legacy_rows_are_excluded():
    doc = recording([9, 11, 11])
    doc["windows"][0]["features"]["values"]["configured_capacity"] = None
    doc["windows"][1]["capacity_outlook"] = {"state": "missing_limit"}
    del doc["windows"][2]["capacity_outlook"]
    total = evaluate([doc])["totals"]
    assert total["missing_limit_windows"] == 2 and total["missing_outlook_windows"] == 1
    assert total["usable_windows"] == 0 and total["coverage"] is None


def test_runs_cameras_and_zones_are_isolated_even_when_times_overlap():
    doc = recording([8], {0: 2})
    for other in (recording([10], zone="exit"), recording([12], camera="two")):
        doc["windows"].extend(other["windows"])
    report = evaluate([doc, recording([10], run="two"), recording([12], name="b")])
    total = report["totals"]
    assert total["initial_at_or_above"] == 4 and total["crossings"] == 0
    assert total["incomplete_warnings"] == 1 and total["coverage"] is None


@pytest.mark.parametrize("error", ["duplicate", "identity", "page", "empty", "version", "horizon"])
def test_rejects_ambiguous_input(error):
    doc = recording([8, 10], {0: 2})
    if error == "duplicate":
        doc["windows"].append(doc["windows"][0])
    elif error == "identity":
        doc["windows"][1]["analysis_id"] = "other"
    elif error == "page":
        doc["next_cursor"] = "next"
    elif error == "empty":
        doc["windows"] = []
    elif error == "version":
        doc["windows"][0]["capacity_outlook"]["version"] = "capacity.v2"
    else:
        del doc["windows"][0]["capacity_outlook"]["horizon_s"]
    with pytest.raises(ValueError):
        evaluate([doc])


def test_external_cli_separates_simulations_and_protects_inputs(tmp_path):
    original = recording([8, 10], {0: 1})
    simulated = recording([8, 10], {0: 1}, run="hall-SIMULATION-ONLY")
    with pytest.raises(ValueError):
        evaluate([original, simulated])
    with pytest.raises(ValueError):
        evaluate([original, original])
    path = tmp_path / "results.json"
    path.write_text(json.dumps(simulated), encoding="utf-8")
    script = Path(__file__).resolve().parents[2] / "scripts" / "evaluate_capacity.py"
    command = [sys.executable, str(script), "--simulation", str(path)]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["mode"] == "simulation"
    assert "private-name.mp4" not in result.stdout
    assert subprocess.run(command + ["--output", str(path)], cwd=tmp_path, capture_output=True).returncode != 0
    assert json.loads(path.read_text(encoding="utf-8")) == simulated
