"""Compare offline concert harness runs against the same simulated ground truth."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean


TIERS = ("LOW", "MEDIUM", "HIGH", "CRITICAL")
PREDICTIONS = (*TIERS, "INSUFFICIENT_DATA")
FPS = 12
WIDTH, HEIGHT = 1600, 900
OVERLAP = (56, 80)
CLIPS = {"quick": (56, 80), "concert": (0, 120)}
SOURCE_FIELDS = ("display_name", "size_bytes", "duration_s", "fps", "width", "height", "codec", "frame_count")
POLICY = {"id": "crowdguard-default", "version": "0.2.0", "assessment_status": "EXPERIMENTAL"}


@dataclass(frozen=True)
class Reading:
    count: float
    tier: str


def density_tier(density: float) -> str:
    if density > 5:
        return "CRITICAL"
    if density >= 3.5:
        return "HIGH"
    return "MEDIUM" if density >= 2 else "LOW"


def _number(value, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{label} must be a finite non-negative number")
    return value


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _zones(folder: Path, name: str) -> dict:
    zones = _read(folder / f"{name}-saved.json")
    if not isinstance(zones, list) or not zones:
        raise ValueError(f"{folder}/{name} must have an ordered list of saved zones")
    by_id = {}
    for zone in zones:
        zone_id = zone["zone_id"]
        if not isinstance(zone_id, str) or not zone_id or zone_id in by_id:
            raise ValueError(f"{folder}/{name} has an invalid or duplicated zone ID")
        if not _number(zone["floor_area_m2"], f"{zone_id} floor area"):
            raise ValueError(f"{zone_id} floor area must be positive")
        if len(zone["points"]) < 3 or any(
            len(point) != 2 or any(_number(value, f"{zone_id} coordinate") > 1 for value in point)
            for point in zone["points"]
        ):
            raise ValueError(f"{zone_id} must have a normalized polygon")
        by_id[zone_id] = zone
    return by_id


def _truth(rows, zones: dict, duration: int) -> dict:
    if set(rows) != set(zones):
        raise ValueError("Truth zone IDs differ from the saved map")
    truth = {}
    for zone_id, values in rows.items():
        if len(values) != duration:
            raise ValueError(f"{zone_id} truth does not cover exactly {duration} one-second windows")
        for index, (average, end, tier) in enumerate(values):
            average = _number(average, f"{zone_id}/{index} truth count")
            if type(end) is not int or end < 0:
                raise ValueError(f"{zone_id}/{index} truth end count must be a non-negative integer")
            if tier != density_tier(average / zones[zone_id]["floor_area_m2"]):
                raise ValueError(f"{zone_id}/{index} truth tier disagrees with the saved floor area")
            truth[zone_id, index] = Reading(average, tier)
    return truth


def _result(data: dict, zones: dict, duration: int, expected: set) -> dict:
    if data["schema_version"] != "results.v1" or data.get("next_cursor") is not None:
        raise ValueError("Expected one complete results.v1 export")
    source = data["source"]
    if (source["duration_s"], source["fps"], source["width"], source["height"], source["frame_count"]) != (
        duration, FPS, WIDTH, HEIGHT, duration * FPS
    ):
        raise ValueError("Source dimensions, duration or frame rate differ from the simulation")
    if any(data["policy"].get(key) != value for key, value in POLICY.items()):
        raise ValueError("Expected CrowdGuard's experimental density policy v0.2.0")
    reading = {}
    for row in data["windows"]:
        if (row["analysis_id"], row["run_id"]) != (data["analysis_id"], data["run_id"]):
            raise ValueError("A result mixes multiple analyses or runs")
        zone_id = row["zone_id"]
        window = row["window"]
        index = window["index"]
        key = (zone_id, index)
        if type(index) is not int or key not in expected or key in reading:
            raise ValueError(f"Invalid, foreign or duplicated window {key}")
        if (window["start_s"], window["end_s"]) != (index, index + 1):
            raise ValueError(f"{key} does not align with its one-second truth window")
        values = row["features"]["values"]
        count = _number(values["people_count_avg"], f"{key} result count")
        tier = row["assessment"]["level"]
        if tier not in PREDICTIONS:
            raise ValueError(f"{key} has an unknown assessment tier")
        if tier in TIERS:
            density = _number(values["density_people_per_m2"], f"{key} result density")
            # The count is exported at three decimals, while density retains the unrounded value.
            if not math.isclose(count, density * zones[zone_id]["floor_area_m2"], rel_tol=0, abs_tol=0.00051):
                raise ValueError(f"{key} reported density disagrees with count and saved floor area")
            if tier != density_tier(density):
                raise ValueError(f"{key} result tier disagrees with its experimental density band")
        reading[key] = Reading(count, tier)
    if reading.keys() != expected:
        raise ValueError("Result windows are missing from the complete truth grid")
    return reading


def _source_digest(folder: Path, data: dict) -> str | None:
    analysis_id = data["analysis_id"]
    if not isinstance(analysis_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", analysis_id):
        raise ValueError("Invalid analysis ID in results")
    path = folder / "files" / "uploads" / analysis_id / "source"
    if not path.is_file():
        return None
    if path.stat().st_size != data["source"]["size_bytes"]:
        raise ValueError(f"{path} size disagrees with the results source metadata")
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _metrics(truth: dict, predictions: dict, keys: list) -> dict:
    errors = [predictions[key].count - truth[key].count for key in keys]
    pairs = Counter((truth[key].tier, predictions[key].tier) for key in keys)
    matched = sum(pairs[tier, tier] for tier in TIERS)
    tp = pairs["CRITICAL", "CRITICAL"]
    fp = sum(pairs[tier, "CRITICAL"] for tier in TIERS if tier != "CRITICAL")
    fn = sum(pairs["CRITICAL", tier] for tier in PREDICTIONS if tier != "CRITICAL")
    return {
        "windows": len(keys),
        "mae_people": mean(map(abs, errors)),
        "signed_bias_people": mean(errors),
        "tier_matches": matched,
        "tier_agreement": matched / len(keys),
        "tier_confusion": {actual: {predicted: pairs[actual, predicted] for predicted in PREDICTIONS} for actual in TIERS},
        "critical": {
            "tp": tp, "fp": fp, "fn": fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
        },
    }


def compare(truth_path: Path, baseline: Path, candidate: Path) -> dict:
    all_truth = _read(truth_path)
    if not isinstance(all_truth, dict) or set(all_truth) != set(CLIPS):
        raise ValueError("Expected distinct quick and concert entries in the truth JSON")
    report = {
        "scope": "Synthetic concert. Quick reuses concert source seconds [56,80) with a different zone map. Clips are reported separately.",
        "label_policy": POLICY,
        "clips": {},
    }
    for name, (start, end) in CLIPS.items():
        try:
            baseline_zones = _zones(baseline, name)
            candidate_zones = _zones(candidate, name)
            if list(baseline_zones.items()) != list(candidate_zones.items()):
                raise ValueError("Saved zone order, geometry or metadata changed across runs")
            before = _read(baseline / f"{name}-results.json")
            after = _read(candidate / f"{name}-results.json")
            if any(before["source"][key] != after["source"][key] for key in SOURCE_FIELDS):
                raise ValueError("Source metadata changed across runs")
            if not before["policy"].get("sha256") or before["policy"] != after["policy"]:
                raise ValueError("Policy digest or metadata changed across runs")
            reference = _truth(all_truth[name], baseline_zones, end - start)
            control = _result(before, baseline_zones, end - start, set(reference))
            variant = _result(after, candidate_zones, end - start, set(reference))
            before_cameras = {row["camera_id"] for row in before["windows"]}
            after_cameras = {row["camera_id"] for row in after["windows"]}
            if len(before_cameras) != 1 or before_cameras != after_cameras:
                raise ValueError("Camera identity differs or is mixed within a run")
            before_hash = _source_digest(baseline, before)
            after_hash = _source_digest(candidate, after)
            if before_hash and after_hash and before_hash != after_hash:
                raise ValueError("Source bytes changed across runs")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{name}: {error}") from error
        subsets = {"all": list(reference)}
        if name == "concert":
            at_start, at_end = OVERLAP
            subsets.update({
                "source_56_to_80_s": [key for key in reference if at_start <= key[1] < at_end],
                "rest_of_concert": [key for key in reference if not at_start <= key[1] < at_end],
            })
        by_subset = {}
        for subset, keys in subsets.items():
            by_zone = {}
            for zone in baseline_zones:
                zone_keys = [key for key in keys if key[0] == zone]
                by_zone[zone] = {
                    "baseline": _metrics(reference, control, zone_keys),
                    "candidate": _metrics(reference, variant, zone_keys),
                }
            by_subset[subset] = {
                "baseline": _metrics(reference, control, keys), "candidate": _metrics(reference, variant, keys),
                "zones": by_zone,
            }
        report["clips"][name] = {
            "source_range_s": [start, end],
            "source_sha256": before_hash if before_hash == after_hash else None,
            "zone_areas_m2": {zone: config["floor_area_m2"] for zone, config in baseline_zones.items()},
            "subsets": by_subset,
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--truth", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = compare(args.truth, args.baseline, args.candidate)
        payload = json.dumps(report, indent=2, allow_nan=False)
        if args.output:
            args.output.write_text(payload + "\n", encoding="utf-8")
        else:
            print(payload)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Comparison failed: {error}\n")


if __name__ == "__main__":
    main()
