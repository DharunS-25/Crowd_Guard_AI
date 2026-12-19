"""Orchestrator evidence must remain isolated by zone and target window."""

from crowdguard.models.base import CountTrendAdapter
from crowdguard.models.orchestrator import Orchestrator, ProjectionProducer
from crowdguard_contracts.features import DataQuality
from crowdguard_contracts.evidence import InferenceStatus
from tests.fixtures.models.fakes import COUNTS_PRODUCER, FakeVenueRiskAdapter
from tests.fixtures.models.windows import make_windows


def test_orchestrator_builds_separate_temporal_evidence_for_each_zone():
    windows = make_windows(zones=("A", "B"), n=3)
    orchestrator = Orchestrator(
        [FakeVenueRiskAdapter({"A": "HIGH", "B": "LOW"})],
        producers=[COUNTS_PRODUCER],
    )

    evidence = orchestrator.run(windows)

    assert set(evidence) == {(zone, index) for zone in ("A", "B") for index in range(3)}
    assert evidence[("A", 1)][0].inference_status is InferenceStatus.OK
    assert evidence[("A", 1)][0].zone_id == "A"
    assert evidence[("A", 1)][0].input.rows_used == 2
    assert evidence[("B", 1)][0].zone_id == "B"
    assert evidence[("B", 1)][0].input.rows_used == 2
    assert evidence[("A", 1)][0].probabilities["HIGH"] == 0.8
    assert evidence[("B", 1)][0].probabilities["LOW"] == 0.8


def test_count_direction_is_causal_and_zone_local():
    model = CountTrendAdapter(1.0)
    spec = model.descriptor()
    assert spec.eligible_for_severity is False
    engine = Orchestrator([model], [ProjectionProducer(spec.feature_schema)])
    rows = make_windows(zones=("north", "south"), n=7, override={
        (zone, i): {"people_count_end": count}
        for i in range(7)
        for zone, count in (("north", i + 1 if i < 6 else 1), ("south", 12 - i))
    })
    output = engine.run(reversed(rows))
    assert output["north", 4][0].reason == "WARMUP_INCOMPLETE"
    for zone, label in [("north", "RISING"), ("south", "FALLING")]:
        forecast = output[zone, 5][0]
        assert forecast.input.rows_used == 6 and forecast.input.last_row_s == 6
        assert forecast.probabilities[label] == 0.95
        assert forecast.probabilities == engine.run(rows[:-2])[zone, 5][0].probabilities
        assert output[zone, 6][0].input.first_row_s == 1


def test_count_direction_rejects_bad_history_and_recovers_after_it_expires():
    model = CountTrendAdapter(1)
    engine = Orchestrator([model], [ProjectionProducer(model.descriptor().feature_schema)])
    rows = make_windows(zones=("entry",), n=7)
    for warning in ("NO_DETECTIONS", "FRAMES_DROPPED", "FPS_FALLBACK_USED"):
        quality = DataQuality(state="OK", warnings=[warning])
        out = engine.run([rows[0].model_copy(update={"data_quality": quality}), *rows[1:]])
        assert out["entry", 5][0].reason == "FEATURE_INVALID"
        assert out["entry", 6][0].probabilities["UNCHANGED"] == 0.95
    assert engine.run(rows[:2] + rows[3:])["entry", 6][0].reason == "SEQUENCE_GAP"
    for bad in (-1, 0.5, None):
        corrupted = make_windows(zones=("entry",), n=6, override={("entry", 2): {"people_count_end": bad}})
        assert engine.run(corrupted)["entry", 5][0].reason == "FEATURE_INVALID"
