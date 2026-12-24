"""Evaluate explicitly configured, sourced rule signals."""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real
from typing import Dict, Iterable, List, Optional, Sequence

from crowdguard_contracts.assessment import ReasonCode, RuleSignal, RiskLevel, WarningCode
from crowdguard_contracts.features import DataQualityState, ZoneWindowFeatures


@dataclass(frozen=True)
class RuleDefinition:
    signal_id: str
    feature: str
    thresholds: Optional[Dict[str, float]]
    threshold_source: Optional[str]
    aggregation: str = "current"
    window_count: int = 1
    role: str = "assessment"
    direction: str = "increasing"


def evaluate_rule_signals(
    window: ZoneWindowFeatures,
    definitions: Iterable[RuleDefinition],
    *,
    history: Sequence[ZoneWindowFeatures] = (),
    allowed_quality_states: Iterable[str] = ("OK",),
    temporal_reasons: Optional[List[ReasonCode]] = None,
) -> List[RuleSignal]:
    """Return one inspectable signal per configured policy rule."""

    signals: List[RuleSignal] = []
    for definition in definitions:
        if definition.thresholds is None:
            signals.append(
                RuleSignal(
                    signal_id=definition.signal_id,
                    status="NOT_CONFIGURED",
                    threshold_source=definition.threshold_source,
                )
            )
            continue

        value = window.values.get(definition.feature)
        if definition.aggregation != "current":
            value, reason = temporal_value(window, definition, history, allowed_quality_states)
            if reason is not None and temporal_reasons is not None and definition.role != "escalation_only":
                temporal_reasons.append(reason)
        if (
            window.data_quality.state is DataQualityState.INVALID
            or not isinstance(value, Real)
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or (definition.role == "density_baseline" and (
                value < 0 or WarningCode.NO_DETECTIONS.value in window.data_quality.warnings
            ))
        ):
            signals.append(
                RuleSignal(
                    signal_id=definition.signal_id,
                    status="INSUFFICIENT_DATA",
                    threshold_source=definition.threshold_source,
                )
            )
            continue

        numeric_value = float(value)
        # MEDIUM and HIGH include their thresholds. CRITICAL begins strictly beyond its threshold.
        sign = -1 if definition.direction == "decreasing" else 1
        score = sign * numeric_value
        if "CRITICAL" in definition.thresholds and score > sign * definition.thresholds["CRITICAL"]:
            finding = RiskLevel.CRITICAL
        elif score >= sign * definition.thresholds["HIGH"]:
            finding = RiskLevel.HIGH
        elif score >= sign * definition.thresholds["MEDIUM"]:
            finding = RiskLevel.MEDIUM
        else:
            finding = RiskLevel.LOW
        signals.append(
            RuleSignal(
                signal_id=definition.signal_id,
                status="OK",
                value=numeric_value,
                finding=finding,
                threshold_source=definition.threshold_source,
            )
        )
    return signals


def temporal_value(window, definition, history, allowed_quality_states):
    previous = definition.window_count - 1
    sequence = [*history[-previous:], window]
    if len(sequence) < definition.window_count:
        reason = ReasonCode.WARMUP_INCOMPLETE if window.window.index < previous else ReasonCode.SEQUENCE_GAP
        return None, reason

    for left, right in zip(sequence, sequence[1:]):
        if (
            left.camera_id != right.camera_id
            or left.zone_id != right.zone_id
            or left.feature_schema != right.feature_schema
            or left.window.index + 1 != right.window.index
            or not math.isclose(left.window.end_s, right.window.start_s, rel_tol=0, abs_tol=1e-6)
        ):
            return None, ReasonCode.SEQUENCE_GAP

    values = []
    for item in sequence:
        if item.data_quality.state is DataQualityState.INVALID:
            return None, ReasonCode.FEATURE_INVALID
        if item.data_quality.state.value not in allowed_quality_states:
            return None, ReasonCode.FEATURE_STALE
        value = item.values.get(definition.feature)
        if not isinstance(value, Real) or isinstance(value, bool) or not math.isfinite(value):
            return None, ReasonCode.FEATURE_INVALID
        values.append(float(value))

    if definition.aggregation == "delta":
        result = values[-1] - values[0]
    else:
        result = math.fsum(value / len(values) for value in values)
    if not math.isfinite(result):
        return None, ReasonCode.FEATURE_INVALID
    return result, None
