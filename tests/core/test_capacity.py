import pytest

from crowdguard.capacity import CapacityTracker
from tests.fixtures.models.windows import make_windows


def samples(counts, limit=10, interval=1.0):
    return make_windows(zones=("gate",), n=len(counts), interval=interval,
                        override={("gate", i): {"people_count_end": count, "configured_capacity": limit}
                                  for i, count in enumerate(counts)})


def test_uses_source_time_and_never_looks_ahead():
    tracker = CapacityTracker()
    observations = [tracker.observe(w) for w in samples([2, 4, 6, 8, 10, 11], interval=.5)]
    assert [o.state for o in observations] == ["warming_up"] * 3 + ["approaching", "at_limit", "at_limit"]
    estimate = observations[3]
    assert (estimate.eta_s, estimate.rate_per_s, estimate.horizon_s, estimate.rising_pairs) == (.5, 4, 1.5, 6)
    assert observations[-1].eta_s is None


@pytest.mark.parametrize("counts", [[2, 3, 4, 5], [2, 8, 2, 9], [9, 8, 7, 6], [6, 7, 9, 8], [8, 8, 8, 8]])
def test_no_warning_for_distant_limit_noise_flat_or_latest_decline(counts):
    tracker = CapacityTracker()
    outcome = [tracker.observe(w) for w in samples(counts)][-1]
    assert outcome.state == "no_projection" and outcome.eta_s is None


def test_invalid_or_discontinuous_history_cannot_issue_warning():
    for issue in ("NO_DETECTIONS", "FPS_FALLBACK_USED", "FRAMES_DROPPED", "gap", "limit", "camera", "zone", "missing_frame"):
        rows = samples([2, 4, 6, 8])
        if issue == "gap":
            del rows[1]
        elif issue == "limit":
            rows[1].values["configured_capacity"] = 15
        elif issue in ("camera", "zone"):
            rows[1] = rows[1].model_copy(update={issue + "_id": "another"})
        elif issue == "missing_frame":
            rows[1] = rows[1].model_copy(update={"data_quality": rows[1].data_quality.model_copy(update={"frames_decoded": 9})})
        else:
            rows[1].data_quality.warnings.append(issue)
        tracker = CapacityTracker()
        assert [tracker.observe(w) for w in rows][-1].state == "warming_up"


def test_missing_limit_and_unreliable_count_do_not_imply_safety():
    tracker = CapacityTracker()
    assert tracker.observe(samples([10], None)[0]).state == "missing_limit"
    assert tracker.observe(samples([None])[0]).state == "unreliable"
    assert tracker.observe(samples([12.5])[0]).state == "unreliable"
    assert tracker.observe(samples([11], 10.5)[0]).state == "missing_limit"
