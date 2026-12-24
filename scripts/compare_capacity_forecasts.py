"""Offline CG-03 comparison of saved capacity.v1 warnings with two causal baselines."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from statistics import median
import sys
from typing import Iterable

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "packages" / "contracts")]

from pydantic import ValidationError

from crowdguard_contracts.monitor import CapacityOutlook
from crowdguard_contracts.results import ResultsResponse, ZoneWindowResult
from scripts import evaluate_capacity as benchmark


STORED = "capacity.v1"
CANDIDATE = "short_history.v1"
UNCHANGED = "unchanged"
METHODS = (STORED, CANDIDATE, UNCHANGED)
STEPS = 3


def _count(row: ZoneWindowResult):
    return row.features.values["people_count_end"]


def _forecast(previous: ZoneWindowResult | None, current: ZoneWindowResult) -> CapacityOutlook:
    """Receive only the latest pair within a valid CG-01 segment."""
    remaining = current.features.values["configured_capacity"] - _count(current)
    if remaining <= 0:
        return CapacityOutlook(state="at_limit")
    if previous is None:
        return CapacityOutlook(state="warming_up")

    elapsed = current.window.end_s - previous.window.end_s
    rate = (_count(current) - _count(previous)) / elapsed
    accumulation = current.features.values.get("accumulation_people_per_s")
    if accumulation is not None:
        if type(accumulation) not in (float, int) or not math.isfinite(accumulation):
            return CapacityOutlook(state="no_projection")
        rate = min(rate, accumulation)
    if not math.isfinite(rate) or rate <= 0:
        return CapacityOutlook(state="no_projection")
    horizon = STEPS * (current.window.end_s - current.window.start_s)
    eta = remaining / rate
    if eta > horizon + benchmark.EPS:
        return CapacityOutlook(state="no_projection")
    return CapacityOutlook(state="approaching", eta_s=eta, horizon_s=horizon, rate_per_s=rate)


def _variants(segment):
    short, unchanged = [], []
    previous = None
    for row in segment:
        # In-memory alternatives use the same observation and scoring interface.
        short.append(row.model_copy(update={"capacity_outlook": _forecast(previous, row)}))
        state = "at_limit" if _count(row) >= row.features.values["configured_capacity"] else "no_projection"
        unchanged.append(row.model_copy(update={"capacity_outlook": CapacityOutlook(state=state)}))
        previous = row
    return {STORED: segment, CANDIDATE: short, UNCHANGED: unchanged}


@dataclass
class Scores:
    counts: Counter = field(default_factory=Counter)
    decisions: Counter = field(default_factory=Counter)
    leads: list[float] = field(default_factory=list)

    def add(self, other: Scores):
        self.counts.update(other.counts)
        self.decisions.update(other.decisions)
        self.leads.extend(other.leads)

    def score_events(self, segment, events):
        warnings, missed = [], []
        benchmark._score_segment(segment, warnings, missed)
        outcomes = Counter(w["outcome"] for w in warnings)
        self.counts.update(crossings=outcomes["hit"] + len(missed), covered=outcomes["hit"],
                           missed=len(missed), warnings=len(warnings), duplicate_warnings=outcomes["duplicate"],
                           false_warnings=outcomes["false"], incomplete_warnings=outcomes["incomplete"])
        self.leads.extend(w["lead_s"] for w in warnings if w["outcome"] == "hit")
        first = segment[0]
        for warning in warnings:
            events.append(dict(camera_id=first.camera_id, zone_id=first.zone_id, **warning))
        for at in missed:
            events.append(dict(camera_id=first.camera_id, zone_id=first.zone_id,
                               outcome="missed", crossing_at_s=at))

    def summary(self, seconds):
        n = sum(self.decisions.values())
        matrix = {key: self.decisions[key] for key in ("tp", "tn", "fp", "fn")}
        matrix.update(n=n, accuracy=(matrix["tp"] + matrix["tn"]) / n if n else None)
        crossings = self.counts["crossings"]
        return dict(self.counts,
                    coverage=self.counts["covered"] / crossings if crossings else None,
                    false_per_zone_hour=self.counts["false_warnings"] * 3600 / seconds if seconds else None,
                    lead_s={"n": len(self.leads), "min": min(self.leads, default=None),
                            "median": median(self.leads) if self.leads else None,
                            "max": max(self.leads, default=None)},
                    decisions=matrix)


def _score_decisions(variants, scores):
    """Compare yes/no decisions only where the same complete horizon is observed."""
    segment = variants[STORED]
    limit = segment[0].features.values["configured_capacity"]
    for index in range(len(segment) - STEPS):
        row = segment[index]
        if _count(row) >= limit:
            continue
        step = row.window.end_s - row.window.start_s
        future = segment[index+1:index+1+STEPS]
        if any(abs(item.window.end_s - row.window.end_s - i * step) > benchmark.EPS
               for i, item in enumerate(future, 1)):
            continue
        saved = row.capacity_outlook
        if saved.state == "approaching" and abs(saved.horizon_s - STEPS * step) > benchmark.EPS:
            continue
        actual = any(_count(item) >= limit for item in future)
        for method, rows in variants.items():
            warned = rows[index].capacity_outlook.state == "approaching"
            key = ("tp" if actual else "fp") if warned else ("fn" if actual else "tn")
            scores[method].decisions[key] += 1


def _scores():
    # Return explicit zero counts even for recordings without usable limits.
    fields = ("crossings", "covered", "missed", "warnings", "duplicate_warnings",
              "false_warnings", "incomplete_warnings")
    return {name: Scores(Counter(dict.fromkeys(fields, 0))) for name in METHODS}


def compare(documents: Iterable[dict], *, simulation: bool = False) -> dict:
    """Keep recorded and hypothetical limits separate. Never write to the input."""
    documents = list(documents)
    # This enforces the benchmark's run identity, simulation policy and validation.
    reference = benchmark.evaluate(documents, simulation=simulation)
    pooled = _scores()
    runs = []
    total_seconds = 0.0
    for raw, original in zip(documents, reference["runs"]):
        doc = ResultsResponse.model_validate(raw)
        groups = defaultdict(list)
        for row in doc.windows:
            groups[row.camera_id, row.zone_id].append(row)
        scores = _scores()
        events = {method: [] for method in METHODS}
        seconds = 0.0
        for group in groups.values():
            for segment in benchmark._segments(group, Counter()):
                seconds += sum(r.window.end_s - r.window.start_s for r in segment)
                variants = _variants(segment)
                for method, rows in variants.items():
                    scores[method].score_events(rows, events[method])
                _score_decisions(variants, scores)

        methods = {}
        for method, score in scores.items():
            if score.counts["crossings"] != original["totals"]["crossings"]:
                raise ValueError("Inconsistent crossing set between methods")
            if method == STORED and any(original["totals"][k] != v for k, v in score.counts.items()):
                raise ValueError("Stored forecast scoring differs from CG-01")
            methods[method] = dict(**score.summary(seconds), events=events[method])
            pooled[method].add(score)
        runs.append(dict(analysis_id=doc.analysis_id, run_id=doc.run_id,
                         usable_zone_seconds=seconds, methods=methods))
        total_seconds += seconds

    eligibility = {k: v for k, v in reference["totals"].items()
                   if k.endswith("windows") or k in ("discontinuities", "initial_at_or_above", "restart_at_or_above")}
    return dict(mode=reference["mode"], eligible=eligibility, decision_steps=STEPS,
                usable_zone_seconds=total_seconds, runs=runs,
                totals={name: score.summary(total_seconds) for name, score in pooled.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+", help="Complete local results.json artifacts")
    parser.add_argument("--simulation", action="store_true", help="Label hypothetical limits separately")
    parser.add_argument("--output", type=Path, help="Create a new JSON report instead of printing it")
    args = parser.parse_args()
    try:
        docs = (json.loads(path.read_text(encoding="utf-8-sig")) for path in args.results)
        report = compare(docs, simulation=args.simulation)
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
