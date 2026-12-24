"""Score saved capacity.v1 forecasts against later tracked counts, offline."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from statistics import median
import sys
from typing import Iterable

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "contracts"))

from pydantic import ValidationError

from crowdguard_contracts.results import ResultsResponse, ZoneWindowResult


EPS = 1e-6
BAD_TIMING_OR_COUNT = {"NO_DETECTIONS", "FRAMES_DROPPED", "FPS_FALLBACK_USED"}
FIELDS = (
    "windows", "usable_windows", "missing_limit_windows", "missing_outlook_windows",
    "unreliable_windows", "discontinuities", "initial_at_or_above", "restart_at_or_above",
    "crossings", "covered", "missed", "warnings", "duplicate_warnings",
    "false_warnings", "incomplete_warnings",
)


def _whole(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and int(value) == value


def _exclude(row: ZoneWindowResult) -> str | None:
    quality, outlook = row.data_quality, row.capacity_outlook
    limit = row.features.values.get("configured_capacity")
    count = row.features.values.get("people_count_end")
    if (not _whole(limit) or limit <= 0 or "CAPACITY_UNCONFIGURED" in quality.warnings
            or (outlook and outlook.state == "missing_limit")):
        return "missing_limit_windows"
    if outlook is None:
        return "missing_outlook_windows"
    if (outlook.state == "unreliable" or quality.state != "OK"
            or not quality.frames_expected or quality.frames_decoded != quality.frames_expected
            or BAD_TIMING_OR_COUNT.intersection(quality.warnings)
            or not _whole(count) or count < 0):
        return "unreliable_windows"
    return None


def _segments(rows, counts):
    """Yield only contiguous observations under one limit, ordered by source index."""
    segment = []
    previous_index = None
    for row in sorted(rows, key=lambda r: r.window.index):
        window = row.window
        if previous_index == window.index:
            raise ValueError("Duplicate zone window in a recording")
        previous_index = window.index
        if not math.isfinite(window.end_s):
            raise ValueError("Invalid window timing")
        exclusion = _exclude(row)
        if exclusion:
            counts[exclusion] += 1
            if segment:
                yield segment
                segment = []
            continue
        counts["usable_windows"] += 1
        limit = row.features.values["configured_capacity"]
        above = row.features.values["people_count_end"] >= limit
        if segment:
            previous = segment[-1].window
            if (window.index != previous.index + 1 or window.end_s <= previous.end_s
                    or abs(window.start_s - previous.end_s) > EPS
                    or limit != segment[-1].features.values["configured_capacity"]):
                counts["discontinuities"] += 1
                yield segment
                segment = []
        if not segment and above:
            counts["initial_at_or_above" if window.index == 0 else "restart_at_or_above"] += 1
        segment.append(row)
    if segment:
        yield segment


def _score_segment(segment: list[ZoneWindowResult], events: list[dict], missed: list[float]):
    limit = segment[0].features.values["configured_capacity"]
    crossings = [
        current.window.end_s for previous, current in zip(segment, segment[1:])
        if previous.features.values["people_count_end"] < limit <= current.features.values["people_count_end"]
    ]
    matched = set()
    times = [row.window.end_s for row in segment]
    for row in segment:
        outlook = row.capacity_outlook
        if outlook.state != "approaching":
            continue
        if (outlook.horizon_s is None or outlook.eta_s is None or outlook.eta_s > outlook.horizon_s + EPS
                or row.features.values["people_count_end"] >= limit):
            raise ValueError("Warning requires a below-limit count and a valid ETA within its horizon")
        issued = row.window.end_s
        deadline = issued + outlook.horizon_s
        event = dict(issued_at_s=issued, eta_s=outlook.eta_s, horizon_s=outlook.horizon_s)
        # Always use the first later crossing, even if another warning already covered it.
        pos = bisect_right(crossings, issued)
        if pos < len(crossings) and crossings[pos] <= deadline + EPS:
            at = crossings[pos]
            event.update(outcome="duplicate" if at in matched else "hit",
                         crossing_at_s=at, lead_s=at - issued)
            matched.add(at)
        else:
            # A later sample cannot show what the count was at a skipped deadline.
            last = bisect_right(times, deadline + EPS) - 1
            event["outcome"] = "false" if times[last] >= deadline - EPS else "incomplete"
        events.append(event)
    missed.extend(at for at in crossings if at not in matched)


def _metrics(counts, leads):
    result = {field: counts[field] for field in FIELDS}
    result["coverage"] = counts["covered"] / counts["crossings"] if counts["crossings"] else None
    result["median_lead_s"] = median(leads) if leads else None
    return result


def _evaluate_run(doc: ResultsResponse):
    if doc.schema_version != "results.v1" or not doc.windows or doc.next_cursor is not None:
        raise ValueError("Expected a complete nonempty results.v1 artifact")
    groups = defaultdict(list)
    for row in doc.windows:
        if (row.analysis_id, row.run_id) != (doc.analysis_id, doc.run_id):
            raise ValueError("Window belongs to a different analysis or run")
        groups[row.camera_id, row.zone_id].append(row)

    zones, leads = [], []
    totals = Counter()
    for (camera, zone), rows in sorted(groups.items()):
        counts = Counter(windows=len(rows))
        events, missed = [], []
        for segment in _segments(rows, counts):
            _score_segment(segment, events, missed)
        outcomes = Counter(event["outcome"] for event in events)
        times = [event["lead_s"] for event in events if event["outcome"] == "hit"]
        counts.update(crossings=len(times) + len(missed), covered=len(times), missed=len(missed),
                      warnings=len(events), false_warnings=outcomes["false"],
                      incomplete_warnings=outcomes["incomplete"], duplicate_warnings=outcomes["duplicate"])
        zones.append(dict(camera_id=camera, zone_id=zone, events=events, missed_at_s=missed,
                          **_metrics(counts, times)))
        totals.update(counts)
        leads.extend(times)
    return dict(analysis_id=doc.analysis_id, run_id=doc.run_id, zones=zones,
                totals=_metrics(totals, leads)), totals, leads


def evaluate(documents: Iterable[dict], *, simulation: bool = False) -> dict:
    """Aggregate counts across runs, never averaging per-zone percentages."""
    seen = set()
    runs, leads = [], []
    totals = Counter()
    tagged = set()
    for raw in documents:
        doc = ResultsResponse.model_validate(raw)
        key = (doc.analysis_id, doc.run_id)
        if key in seen:
            raise ValueError("Duplicate recording and run")
        seen.add(key)
        tagged.add("SIMULATION-ONLY" in doc.run_id.upper())
        if len(tagged) > 1 or (True in tagged and not simulation):
            raise ValueError("Evaluate simulation runs separately with --simulation")
        run, counts, times = _evaluate_run(doc)
        totals.update(counts)
        leads.extend(times)
        runs.append(run)
    if not runs:
        raise ValueError("Supply at least one saved recording")
    return dict(benchmark="capacity.v1", mode="simulation" if simulation else "recorded",
                runs=runs, totals=_metrics(totals, leads))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+", help="Full local results.json artifacts")
    parser.add_argument("--simulation", action="store_true", help="Score hypothetical limits in a separate report")
    parser.add_argument("--output", type=Path, help="New JSON file. Defaults to standard output")
    args = parser.parse_args()
    try:
        documents = (json.loads(path.read_text(encoding="utf-8-sig")) for path in args.results)
        report = evaluate(documents, simulation=args.simulation)
        text = json.dumps(report, indent=2, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(text)
        else:
            sys.stdout.write(text)
    except ValidationError:
        parser.error("Invalid results.v1 artifact or unsupported capacity outlook")
    except OSError as exc:
        parser.error(f"File operation failed ({exc.strerror})")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
