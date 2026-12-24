"""Decision policy (risk-assessment.md §6): MD-01, MD-05, MD-06, MD-08 at unit level."""

from pathlib import Path

import pytest
import yaml

from crowdguard.models.orchestrator import Orchestrator
from crowdguard.risk.policy import DEFAULT_POLICY_PATH, DecisionPolicy, PolicyError
from crowdguard_contracts.assessment import AssessmentStatus, ReasonCode, RiskLevel
from crowdguard_contracts.errors import ErrorCode
from crowdguard_contracts.features import FeatureSchema, ZoneWindowFeatures
from tests.fixtures.models.fakes import (
    COUNTS_PRODUCER,
    FakeBinaryAnomalyAdapter,
    FakeVenueRiskAdapter,
    UnknownSchemaAdapter,
)
from tests.fixtures.models.windows import make_windows

POLICIES = Path(__file__).resolve().parents[1] / "fixtures" / "policies"


def _assess(policy, adapters, windows):
    policy = policy.bind([a.descriptor() for a in adapters])
    evidence = Orchestrator(adapters, producers=[COUNTS_PRODUCER]).run(windows)
    return {(w.zone_id, w.window.index): policy.assess(w, evidence.get((w.zone_id, w.window.index), [])) for w in windows}


def test_demo_policy_yields_expected_levels_after_warmup():
    out = _assess(DecisionPolicy.load(POLICIES / "demo.yaml"), [FakeVenueRiskAdapter({"A": "HIGH", "B": "LOW", "C": "MEDIUM"})], make_windows())
    assert out[("A", 3)].assessment.level is RiskLevel.HIGH
    assert out[("B", 3)].assessment.level is RiskLevel.LOW
    assert out[("C", 3)].assessment.level is RiskLevel.MEDIUM
    assert out[("A", 3)].assessment.assessment_status is AssessmentStatus.DEMONSTRATION
    assert ReasonCode.MODEL_EVIDENCE_SELECTED in out[("A", 3)].assessment.reason_codes
    # window 0 is warm-up (sequence_length 2): never LOW, always explained
    first = out[("B", 0)].assessment
    assert first.level is RiskLevel.INSUFFICIENT_DATA
    assert ReasonCode.WARMUP_INCOMPLETE in first.reason_codes


def test_default_policy_without_physical_density_is_insufficient_everywhere():
    out = _assess(DecisionPolicy.load(DEFAULT_POLICY_PATH), [], make_windows())
    for result in out.values():
        a = result.assessment
        assert a.level is RiskLevel.INSUFFICIENT_DATA
        assert "PHYSICAL_DENSITY_UNAVAILABLE" in a.reason_codes
        assert a.assessment_status is AssessmentStatus.EXPERIMENTAL
        assert result.rule_signals[0].status == "INSUFFICIENT_DATA"


def test_binary_anomaly_evidence_never_changes_the_level():
    windows = make_windows()
    demo = DecisionPolicy.load(POLICIES / "demo.yaml")
    venue = FakeVenueRiskAdapter({"A": "LOW", "B": "LOW", "C": "LOW"})
    with_binary = _assess(demo, [venue, FakeBinaryAnomalyAdapter()], windows)
    without = _assess(demo, [venue], windows)
    for key in without:
        assert with_binary[key].assessment.level is without[key].assessment.level
    # default policy + only the binary model: still INSUFFICIENT_DATA (no mapping Normal/Anomalous -> severity)
    only_binary = _assess(DecisionPolicy.load(DEFAULT_POLICY_PATH), [FakeBinaryAnomalyAdapter()], windows)
    assert all(r.assessment.level is RiskLevel.INSUFFICIENT_DATA for r in only_binary.values())


def test_policy_mapping_ucsd_label_space_is_refused():
    with pytest.raises(PolicyError) as err:
        DecisionPolicy.load(POLICIES / "maps_ucsd.yaml")
    assert err.value.code is ErrorCode.POLICY_INCOMPLETE


def test_disagreement_requires_an_explicit_rule():
    a = FakeVenueRiskAdapter({"A": "HIGH"}, model_id="venue-a")
    b = FakeVenueRiskAdapter({"A": "LOW"}, model_id="venue-b")
    with pytest.raises(PolicyError):
        DecisionPolicy.load(POLICIES / "demo_no_disagreement_rule.yaml").bind([a.descriptor(), b.descriptor()])
    out = _assess(DecisionPolicy.load(POLICIES / "demo.yaml"), [a, b], make_windows())
    result = out[("A", 3)].assessment
    assert result.level is RiskLevel.HIGH  # highest_severity rule
    assert ReasonCode.MODEL_DISAGREEMENT in result.reason_codes
    assert len(result.evidence_refs) == 2


def test_invalid_window_quality_is_insufficient_data():
    out = _assess(DecisionPolicy.load(POLICIES / "demo.yaml"), [FakeVenueRiskAdapter({"A": "HIGH"})], make_windows(invalid=[("A", 3)]))
    assert out[("A", 3)].assessment.level is RiskLevel.INSUFFICIENT_DATA
    assert ReasonCode.FEATURE_INVALID in out[("A", 3)].assessment.reason_codes


def test_unknown_feature_schema_is_skipped_ineligible():
    evidence = Orchestrator([UnknownSchemaAdapter()], producers=[COUNTS_PRODUCER]).run(make_windows())
    ev = evidence[("A", 3)][0]
    assert ev.inference_status.value == "SKIPPED_INELIGIBLE"
    assert ev.reason == "NO_FEATURE_PRODUCER_FOR_SCHEMA"


def test_rule_signals_use_sourced_thresholds_only():
    windows = make_windows(counts={"A": 6, "B": 3, "C": 0})
    out = _assess(DecisionPolicy.load(POLICIES / "demo_rules.yaml"), [], windows)
    assert out[("A", 0)].assessment.level is RiskLevel.HIGH
    assert out[("B", 0)].assessment.level is RiskLevel.MEDIUM
    assert out[("C", 0)].assessment.level is RiskLevel.LOW
    assert out[("A", 0)].rule_signals[0].threshold_source.startswith("synthetic test fixture")
    assert ReasonCode.POLICY_RULE_MATCHED in out[("A", 0)].assessment.reason_codes


def test_thresholds_without_source_fail_to_load(tmp_path):
    bad = (POLICIES / "demo_rules.yaml").read_text().replace('threshold_source: "synthetic test fixture (tests/fixtures/policies/demo_rules.yaml)"', "threshold_source: null")
    path = tmp_path / "bad.yaml"
    path.write_text(bad)
    with pytest.raises(PolicyError):
        DecisionPolicy.load(path)


def test_policy_identity_and_hash():
    policy = DecisionPolicy.load(DEFAULT_POLICY_PATH)
    assert policy.ref.id == "crowdguard-default" and policy.ref.version == "0.2.0"
    assert len(policy.sha256) == 64


def test_temporal_delta_uses_ordered_windows_from_the_same_zone(tmp_path):
    path = tmp_path / "temporal.yaml"
    path.write_text((POLICIES / "demo_temporal.yaml").read_text().replace("aggregation: mean", "aggregation: delta"))
    policy = DecisionPolicy.load(path)
    first, other_zone, second, *_ = make_windows(
        zones=("A", "B"), override={("A", 1): {"people_count_avg": 3.0}}
    )
    assert ReasonCode.WARMUP_INCOMPLETE in policy.assess(first, []).assessment.reason_codes
    assert ReasonCode.SEQUENCE_GAP in policy.assess(second, [], history=[other_zone]).assessment.reason_codes
    decision = policy.assess(second, [], history=[first])
    assert decision.assessment.level is RiskLevel.HIGH
    assert decision.rule_signals[0].value == 2.0
    invalid = make_windows(zones=("A",), invalid=[("A", 0)])[0]
    assert ReasonCode.FEATURE_INVALID in policy.assess(second, [], history=[invalid]).assessment.reason_codes


def test_non_demo_temporal_policy_requires_named_approver(tmp_path):
    path = tmp_path / "unapproved.yaml"
    path.write_text((POLICIES / "demo_temporal.yaml").read_text().replace("DEMONSTRATION", "EXPERIMENTAL"))
    with pytest.raises(PolicyError, match="named approver"):
        DecisionPolicy.load(path)


def _density_window(density, *, warnings=(), **cues):
    original = make_windows(zones=("A",), n=1)[0]
    values = {**original.values, "density_people_per_m2": density, **cues}
    schema = FeatureSchema(id="zone_window_features", version="2.0.0", columns=list(values))
    return ZoneWindowFeatures(
        camera_id=original.camera_id, zone_id=original.zone_id, window=original.window,
        feature_schema=schema, values=values,
        data_quality=original.data_quality.model_copy(update={"warnings": list(warnings)}),
    )


@pytest.mark.parametrize(("density", "level"), [
    (0, "LOW"), (1.9999, "LOW"), (2, "MEDIUM"), (3.4999, "MEDIUM"),
    (3.5, "HIGH"), (5, "HIGH"), (5.0001, "CRITICAL"),
])
def test_supplied_density_band_boundaries(density, level):
    decision = DecisionPolicy.load(DEFAULT_POLICY_PATH).assess(_density_window(density), [])
    assert decision.assessment.level == level
    assert decision.assessment.assessment_status is AssessmentStatus.EXPERIMENTAL
    assert decision.rule_signals[0].value == density
    assert decision.rule_signals[0].threshold_source


@pytest.mark.parametrize("density", [None, -0.01, float("inf"), float("nan"), "unknown"])
def test_unavailable_or_invalid_density_is_explained(density):
    decision = DecisionPolicy.load(DEFAULT_POLICY_PATH).assess(_density_window(density), [])
    assert decision.assessment.level is RiskLevel.INSUFFICIENT_DATA
    assert "PHYSICAL_DENSITY_UNAVAILABLE" in decision.assessment.reason_codes


def test_no_detections_cannot_produce_low_from_zero_density():
    window = _density_window(0, warnings=["NO_DETECTIONS"])
    decision = DecisionPolicy.load(DEFAULT_POLICY_PATH).assess(window, [])
    assert decision.assessment.level is RiskLevel.INSUFFICIENT_DATA
    assert ReasonCode.FEATURE_INVALID in decision.assessment.reason_codes
    assert decision.rule_signals[0].status == "INSUFFICIENT_DATA"


def _optional_policy(tmp_path, **updates):
    config = yaml.safe_load(DEFAULT_POLICY_PATH.read_bytes())
    cue = next(rule for rule in config["rule_signals"] if rule["feature"] == "speed_change_px_per_s")
    cue.update(thresholds={"MEDIUM": -2, "HIGH": -4}, threshold_source="Synthetic fixture")
    cue.update(updates)
    config["assessment_status"] = "DEMONSTRATION"
    path = tmp_path / "optional.yaml"
    path.write_text(yaml.safe_dump(config))
    return DecisionPolicy.load(path)


def test_sourced_slowdown_escalates_only_an_available_density(tmp_path):
    policy = _optional_policy(tmp_path)
    assert policy.assess(_density_window(1, speed_change_px_per_s=-4), []).assessment.level == "HIGH"
    assert policy.assess(_density_window(1, speed_change_px_per_s=4), []).assessment.level == "LOW"
    assert policy.assess(_density_window(None, speed_change_px_per_s=-4), []).assessment.level == "INSUFFICIENT_DATA"
    assert policy.assess(_density_window(6, speed_change_px_per_s=-4), []).assessment.level == "CRITICAL"


def test_optional_cue_warmup_or_missing_value_preserves_density(tmp_path):
    policy = _optional_policy(tmp_path, aggregation="mean", window_count=2)
    decision = policy.assess(_density_window(4), [])
    assert decision.assessment.level is RiskLevel.HIGH
    assert next(s for s in decision.rule_signals if s.signal_id == "slowdown").status == "INSUFFICIENT_DATA"


def test_optional_cues_require_a_source_and_a_measured_feature(tmp_path):
    with pytest.raises(PolicyError, match="source"):
        _optional_policy(tmp_path, threshold_source=None)
    with pytest.raises(PolicyError, match="numeric"):
        _optional_policy(tmp_path, feature="fall_detected")
