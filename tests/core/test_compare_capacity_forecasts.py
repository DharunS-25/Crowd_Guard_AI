"""Deterministic records for the offline comparison, using CG-01's fixture."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.compare_capacity_forecasts import compare
from scripts.evaluate_capacity import evaluate
from tests.core.test_evaluate_capacity import recording


def candidate(doc):
    return compare([doc])["totals"]["short_history.v1"]


def test_early_jump_is_covered_once_even_with_overlapping_warnings():
    doc = recording([3, 6, 8, 10, 10], {2: 3})
    saved = deepcopy(doc)
    report = compare([doc])
    assert doc == saved
    methods = report["totals"]
    assert report["usable_zone_seconds"] == 5
    assert {m["crossings"] for m in methods.values()} == {1}
    assert methods["unchanged"]["missed"] == 1
    assert methods["unchanged"]["lead_s"]["median"] is None
    assert methods["capacity.v1"]["lead_s"]["median"] == 1
    early = methods["short_history.v1"]
    assert early["covered"] == 1 and early["duplicate_warnings"] == 1
    assert early["lead_s"] == {"n": 1, "min": 2, "median": 2, "max": 2}
    assert early["false_warnings"] == 0


def test_stable_near_limit_and_abrupt_jump_from_flat_history():
    assert candidate(recording([9] * 7))["warnings"] == 0
    flat = candidate(recording([9, 9, 9, 11]))
    assert flat["warnings"] == 0 and flat["missed"] == 1


def test_reversal_is_false_and_partial_followup_is_incomplete():
    result = candidate(recording([3, 8, 4, 4, 4, 9]))
    assert result["false_warnings"] == 1
    assert result["false_per_zone_hour"] == pytest.approx(3600 / 6)
    assert result["incomplete_warnings"] == 1
    assert result["coverage"] is None
    assert result["decisions"] == {"tp": 0, "tn": 2, "fp": 1, "fn": 0, "n": 3, "accuracy": 2/3}


def test_overlapping_decisions_are_distinct_but_crossings_are_unique():
    doc = recording([3, 6, 8, 10, 10, 10], {2: 3})
    report = compare([doc])["totals"]
    assert report["short_history.v1"]["covered"] == 1
    assert report["short_history.v1"]["decisions"] == {
        "tp": 2, "tn": 0, "fp": 0, "fn": 1, "n": 3, "accuracy": 2/3,
    }
    assert report["capacity.v1"]["decisions"]["accuracy"] == 1/3
    assert report["unchanged"]["decisions"]["accuracy"] == 0


def test_unequal_forecast_horizon_excluded_from_all_decision_matrices():
    doc = recording([2, 7, 9, 10, 10], {1: 2})
    report = compare([doc])["totals"]
    assert {method["decisions"]["n"] for method in report.values()} == {1}
    assert report["capacity.v1"]["covered"] == 1
    assert report["capacity.v1"]["decisions"]["fn"] == 1


def test_non_numeric_accumulation_cannot_trigger_a_projection():
    doc = recording([3, 9, 11])
    doc["windows"][1]["features"]["values"]["accumulation_people_per_s"] = "unknown"
    assert candidate(doc)["warnings"] == 0


@pytest.mark.parametrize("issue", ["dropout", "gap", "missing_limit", "changed_limit", "bad_timing"])
def test_history_resets_and_recovers(issue):
    doc = recording([2, 7, 8, 7, 9, 11])
    bad = doc["windows"][2]
    if issue == "dropout":
        bad["data_quality"]["warnings"] = ["NO_DETECTIONS"]
    elif issue == "gap":
        doc["windows"].remove(bad)
    elif issue == "missing_limit":
        bad["features"]["values"]["configured_capacity"] = None
    elif issue == "changed_limit":
        bad["features"]["values"]["configured_capacity"] = 20
    else:
        bad["data_quality"]["warnings"] = ["FPS_FALLBACK_USED"]
    method = candidate(doc)
    assert method["covered"] == 1 and method["lead_s"]["median"] == 1
    assert method["incomplete_warnings"] == 1
    assert method["false_warnings"] == 0


def test_irregular_time_and_signed_accumulation_constrain_rate():
    doc = recording([4, 8, 10])
    for i, row in enumerate(doc["windows"]):
        row["window"].update(start_s=i / 2, end_s=(i+1) / 2)
    values = doc["windows"][1]["features"]["values"]
    values["flow_crossings_per_s_interval"] = 900  # unsigned and cumulative
    values["accumulation_people_per_s"] = 2
    result = compare([doc])["runs"][0]
    event, = result["methods"]["short_history.v1"]["events"]
    assert event["eta_s"] == 1 and event["horizon_s"] == 1.5
    assert event["lead_s"] == .5
    assert result["usable_zone_seconds"] == 1.5
    values["accumulation_people_per_s"] = -2
    assert candidate(doc)["warnings"] == 0
    values["accumulation_people_per_s"] = None
    assert candidate(doc)["lead_s"]["median"] == .5


def test_changing_future_measurements_only_changes_outcomes():
    source = recording([2, 5, 7, 9, 10, 9, 10])
    changed = deepcopy(source)
    for row in changed["windows"][3:]:
        row["features"]["values"].update(people_count_end=1, accumulation_people_per_s=-100)
        row["capacity_outlook"]["state"] = "no_projection"

    def prefix(doc):
        events = compare([doc])["runs"][0]["methods"]["short_history.v1"]["events"]
        return [(e["issued_at_s"], e["eta_s"], e["horizon_s"]) for e in events
                if e["outcome"] != "missed" and e["issued_at_s"] <= 3]

    assert prefix(source) == prefix(changed) == [(2, 5/3, 3), (3, 1.5, 3)]
    assert candidate(source)["covered"] == 1
    assert candidate(changed)["covered"] == 0


def test_cg01_parity_group_isolation_and_pooled_denominators():
    doc = recording([5, 7, 9, 10, 8, 12], {0: 5, 1: 4, 2: 3})
    doc["windows"].extend(recording([10, 10, 10], camera="two")["windows"])
    doc["windows"].extend(recording([9, 9, 9], zone="east")["windows"])
    doc["windows"].reverse()
    docs = [doc, recording([1, 1, 1, 1, 1], run="two"), recording([9], name="b")]
    reference = evaluate(docs)["totals"]
    report = compare(docs)
    for key in ("covered", "missed", "coverage", "warnings", "duplicate_warnings", "false_warnings",
                "incomplete_warnings", "crossings"):
        assert report["totals"]["capacity.v1"][key] == reference[key]
    assert report["usable_zone_seconds"] == 18
    assert {m["crossings"] for m in report["totals"].values()} == {2}
    assert len({m["decisions"]["n"] for m in report["totals"].values()}) == 1
    assert report["totals"]["short_history.v1"]["warnings"] == 2


def test_no_limit_or_legacy_outlook_never_creates_a_score():
    doc = recording([5, 6, 7, 9, 10])
    for index, row in enumerate(doc["windows"]):
        if index % 2:
            del row["capacity_outlook"]
        else:
            row["features"]["values"]["configured_capacity"] = None
    report = compare([doc])
    assert report["usable_zone_seconds"] == 0
    for method in report["totals"].values():
        assert method["coverage"] is method["decisions"]["accuracy"] is method["false_per_zone_hour"] is None


def test_preserves_simulation_boundaries_and_refuses_duplicate_runs():
    real = recording([4, 6, 10])
    sim = recording([4, 6, 10], run="test-SIMULATION-ONLY")
    with pytest.raises(ValueError):
        compare([sim])
    with pytest.raises(ValueError):
        compare([real, sim], simulation=True)
    with pytest.raises(ValueError):
        compare([real, real])


def test_cli_never_overwrites_artifacts_or_exports_source_names(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts" / "compare_capacity_forecasts.py"
    path = tmp_path / "results.json"
    original = json.dumps(recording([2, 6, 11], run="test-SIMULATION-ONLY"))
    path.write_text(original, encoding="utf-8")
    cmd = [sys.executable, str(script), "--simulation", str(path)]
    result = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp_path, check=True)
    assert json.loads(result.stdout)["mode"] == "simulation"
    assert "private-name" not in result.stdout
    assert subprocess.run(cmd + ["--output", str(path)], capture_output=True, cwd=tmp_path).returncode != 0
    assert path.read_text(encoding="utf-8") == original
