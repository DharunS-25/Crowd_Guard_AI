"""Experimental, causal time-to-limit arithmetic. Never used for risk fusion."""
from collections import defaultdict, deque
from itertools import combinations
from math import isclose, isfinite
from statistics import median

from crowdguard_contracts.features import ZoneWindowFeatures
from crowdguard_contracts.monitor import CapacityOutlook


def _whole(value):
    return type(value) in (int, float) and isfinite(value) and int(value) == value


class CapacityTracker:
    """One instance per analysis attempt, with independent rolling zone histories."""

    def __init__(self):
        self._history = defaultdict(lambda: deque(maxlen=4))

    def observe(self, row: ZoneWindowFeatures) -> CapacityOutlook:
        samples = self._history[row.camera_id, row.zone_id]
        limit = row.values.get("configured_capacity")
        count = row.values.get("people_count_end")
        quality, window = row.data_quality, row.window
        if not _whole(limit) or limit <= 0 or "CAPACITY_UNCONFIGURED" in quality.warnings:
            samples.clear()
            return CapacityOutlook(state="missing_limit")
        if (not _whole(count) or count < 0 or quality.state != "OK"
                or not quality.frames_expected or quality.frames_decoded != quality.frames_expected
                or {"NO_DETECTIONS", "FRAMES_DROPPED", "FPS_FALLBACK_USED"}.intersection(quality.warnings)
                or not isfinite(window.end_s) or window.end_s <= window.start_s):
            samples.clear()
            return CapacityOutlook(state="unreliable")

        if samples:
            last, _, previous_limit = samples[-1]
            if (previous_limit != limit or window.index != last.index + 1 or window.end_s <= last.end_s
                    or not isclose(last.end_s, window.start_s, abs_tol=1e-6)):
                samples.clear()
        samples.append((window, count, limit))
        if count >= limit:
            return CapacityOutlook(state="at_limit")
        if len(samples) < 4:
            return CapacityOutlook(state="warming_up")

        slopes = [(b - a) / (right.end_s - left.end_s)
                  for (left, a, _), (right, b, _) in combinations(samples, 2)]
        if not all(isfinite(slope) for slope in slopes):
            samples.clear()
            return CapacityOutlook(state="unreliable")
        rate = median(slopes)
        agreement = sum(s > 0 for s in slopes)
        horizon = window.end_s - samples[0][0].end_s
        eta = (limit - count) / rate if rate > 0 else None
        warn = (agreement >= 5 and count > samples[-2][1] and eta is not None and eta <= horizon)
        return CapacityOutlook(
            state="approaching" if warn else "no_projection",
            eta_s=eta if warn else None, horizon_s=horizon, rate_per_s=rate, rising_pairs=agreement,
        )
