"""Fail-closed YAML decision policy for model and rule evidence."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import yaml

from crowdguard_contracts.assessment import (
    ASSESSMENT_STATUS_ORDER,
    AssessmentStatus,
    PolicyRef,
    ReasonCode,
    RiskLevel,
    RuleSignal,
    SEVERITY_LEVELS,
    WarningCode,
    ZoneRiskAssessment,
    least_validated,
)
from crowdguard_contracts.errors import ErrorCode
from crowdguard_contracts.evidence import InferenceStatus, ModelDescriptor, ModelEvidence
from crowdguard_contracts.features import DataQualityState, ZONE_WINDOW_FEATURES_V2, ZoneWindowFeatures

from .rules import RuleDefinition, evaluate_rule_signals

DEFAULT_POLICY_PATH = Path(__file__).parent / "policies" / "crowdguard-default.yaml"


class PolicyError(ValueError):
    def __init__(self, message: str, code: ErrorCode = ErrorCode.POLICY_INCOMPLETE):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PolicyDecision:
    assessment: ZoneRiskAssessment
    rule_signals: List[RuleSignal]


class DecisionPolicy:
    """Parsed, hashed, and optionally descriptor-bound risk decision policy."""

    def __init__(
        self,
        *,
        policy_id: str,
        version: str,
        owner: str,
        approved_by: Optional[str],
        assessment_status: AssessmentStatus,
        allowed_quality_states: Sequence[str],
        accepted_label_spaces: Mapping[str, Mapping[str, object]],
        rule_definitions: Sequence[RuleDefinition],
        precedence: Optional[str],
        disagreement_rule: Optional[str],
        persistence: Optional[object],
        sha256: str,
        descriptors: Sequence[ModelDescriptor] = (),
    ):
        self.ref = PolicyRef(id=policy_id, version=version)
        self.owner = owner
        self.approved_by = approved_by
        self.assessment_status = assessment_status
        self.allowed_quality_states = frozenset(allowed_quality_states)
        self.accepted_label_spaces = dict(accepted_label_spaces)
        self.rule_definitions = list(rule_definitions)
        self.precedence = precedence
        self.disagreement_rule = disagreement_rule
        self.persistence = persistence
        self.sha256 = sha256
        self._descriptors = list(descriptors)

    @classmethod
    def load(cls, path: Path | str) -> "DecisionPolicy":
        policy_path = Path(path)
        try:
            payload = policy_path.read_bytes()
        except OSError as exc:
            raise PolicyError(f"policy cannot be read: {policy_path}") from exc
        try:
            raw = yaml.safe_load(payload)
        except yaml.YAMLError as exc:
            raise PolicyError("policy YAML is invalid") from exc
        if not isinstance(raw, dict):
            raise PolicyError("policy must be a YAML mapping")

        required = {
            "policy_id",
            "version",
            "owner",
            "approved_by",
            "assessment_status",
            "allowed_quality_states",
            "accepted_label_spaces",
            "rule_signals",
            "precedence",
            "disagreement_rule",
            "persistence",
        }
        missing = sorted(required - raw.keys())
        if missing:
            raise PolicyError(f"policy is missing required fields: {', '.join(missing)}")

        try:
            policy_status = AssessmentStatus(raw["assessment_status"])
        except (TypeError, ValueError) as exc:
            raise PolicyError("policy assessment_status is invalid") from exc

        allowed_quality = raw["allowed_quality_states"]
        if not isinstance(allowed_quality, list) or not allowed_quality:
            raise PolicyError("allowed_quality_states must be a non-empty list")
        valid_quality = {state.value for state in DataQualityState}
        if any(state not in valid_quality for state in allowed_quality):
            raise PolicyError("allowed_quality_states contains an unknown state")

        accepted = raw["accepted_label_spaces"]
        if not isinstance(accepted, dict):
            raise PolicyError("accepted_label_spaces must be a mapping")
        if "ucsd_binary_anomaly" in accepted:
            raise PolicyError("UCSD binary anomaly labels cannot be mapped to venue severity")
        for label_space, settings in accepted.items():
            if not isinstance(label_space, str) or not isinstance(settings, dict):
                raise PolicyError("accepted label-space entries must be mappings")
            if "min_validation_status" not in settings or "require_calibrated" not in settings:
                raise PolicyError(f"accepted label space {label_space!r} is incomplete")
            try:
                AssessmentStatus(settings["min_validation_status"])
            except (TypeError, ValueError) as exc:
                raise PolicyError(f"accepted label space {label_space!r} has invalid validation status") from exc
            if not isinstance(settings["require_calibrated"], bool):
                raise PolicyError(f"accepted label space {label_space!r} require_calibrated must be boolean")

        rule_definitions = cls._parse_rules(raw["rule_signals"])
        precedence = raw["precedence"]
        if precedence not in (None, "model_only", "rules_only"):
            raise PolicyError("policy precedence is unsupported")
        if any(rule.role != "assessment" for rule in rule_definitions):
            baselines = [rule for rule in rule_definitions if rule.role == "density_baseline"]
            if len(baselines) != 1 or precedence != "rules_only":
                raise PolicyError("density and escalation rules require one density baseline and rules_only precedence")
        disagreement_rule = raw["disagreement_rule"]
        if disagreement_rule not in (None, "highest_severity"):
            raise PolicyError("policy disagreement_rule is unsupported")
        persistence = raw["persistence"]
        if persistence is not None:
            # No persistence semantics have been approved or implemented yet.
            raise PolicyError("persistence must remain unconfigured until its policy is defined")

        for name in ("policy_id", "version", "owner"):
            if not isinstance(raw[name], str) or not raw[name].strip():
                raise PolicyError(f"{name} must be a non-empty string")
        if raw["approved_by"] is not None and not isinstance(raw["approved_by"], str):
            raise PolicyError("approved_by must be a string or null")
        temporal_rules = [rule for rule in rule_definitions if rule.aggregation != "current"]
        if temporal_rules:
            if precedence != "rules_only":
                raise PolicyError("temporal rules require rules_only precedence")
            if policy_status is not AssessmentStatus.DEMONSTRATION and not (raw["approved_by"] or "").strip():
                raise PolicyError("temporal thresholds require a named approver")

        return cls(
            policy_id=raw["policy_id"],
            version=raw["version"],
            owner=raw["owner"],
            approved_by=raw["approved_by"],
            assessment_status=policy_status,
            allowed_quality_states=allowed_quality,
            accepted_label_spaces=accepted,
            rule_definitions=rule_definitions,
            precedence=precedence,
            disagreement_rule=disagreement_rule,
            persistence=persistence,
            sha256=hashlib.sha256(payload).hexdigest(),
        )

    @staticmethod
    def _parse_rules(raw_rules: object) -> List[RuleDefinition]:
        if not isinstance(raw_rules, list):
            raise PolicyError("rule_signals must be a list")
        parsed: List[RuleDefinition] = []
        seen_ids = set()
        for raw in raw_rules:
            if not isinstance(raw, dict):
                raise PolicyError("each rule signal must be a mapping")
            signal_id = raw.get("signal_id")
            feature = raw.get("feature")
            if not isinstance(signal_id, str) or not signal_id.strip() or signal_id in seen_ids:
                raise PolicyError("rule signal IDs must be unique non-empty strings")
            if not isinstance(feature, str) or not feature.strip():
                raise PolicyError(f"rule {signal_id!r} feature must be a non-empty string")
            seen_ids.add(signal_id)

            role = raw.get("role", "assessment")
            if role not in ("assessment", "density_baseline", "escalation_only"):
                raise PolicyError(f"rule {signal_id!r} role is unsupported")
            direction = raw.get("direction", "increasing")
            if direction not in ("increasing", "decreasing"):
                raise PolicyError(f"rule {signal_id!r} direction is unsupported")
            thresholds = raw.get("thresholds")
            source = raw.get("threshold_source")
            if thresholds is not None:
                if not isinstance(thresholds, dict) or set(thresholds) not in (
                    {"MEDIUM", "HIGH"}, {"MEDIUM", "HIGH", "CRITICAL"},
                ):
                    raise PolicyError(f"rule {signal_id!r} needs MEDIUM and HIGH thresholds, with optional CRITICAL")
                levels = ["MEDIUM", "HIGH"] + (["CRITICAL"] if "CRITICAL" in thresholds else [])
                try:
                    thresholds = {level: float(thresholds[level]) for level in levels}
                except (TypeError, ValueError, OverflowError) as exc:
                    raise PolicyError(f"rule {signal_id!r} thresholds must be numeric") from exc
                cuts = list(thresholds.values())
                ordered = sorted(set(cuts), reverse=direction == "decreasing")
                if not all(math.isfinite(cut) for cut in cuts) or cuts != ordered:
                    raise PolicyError(f"rule {signal_id!r} thresholds must be finite and strictly {direction}")
                if not isinstance(source, str) or not source.strip():
                    raise PolicyError(f"rule {signal_id!r} thresholds require a source")
            elif source is not None and not isinstance(source, str):
                raise PolicyError(f"rule {signal_id!r} threshold_source must be a string or null")
            aggregation = raw.get("aggregation", "current")
            window_count = raw.get("window_count", 1)
            if aggregation not in ("current", "mean", "delta"):
                raise PolicyError(f"rule {signal_id!r} aggregation is unsupported")
            if type(window_count) is not int or not 1 <= window_count <= 120:
                raise PolicyError(f"rule {signal_id!r} window_count must be an integer from 1 to 120")
            if aggregation == "current" and window_count != 1:
                raise PolicyError(f"rule {signal_id!r} current aggregation requires one window")
            if role == "density_baseline" and (
                feature != "density_people_per_m2" or direction != "increasing"
                or thresholds is None or aggregation != "current"
            ):
                raise PolicyError(f"rule {signal_id!r} needs current physical density and sourced increasing thresholds")
            numeric_feature = feature in ZONE_WINDOW_FEATURES_V2.columns and feature != "dominant_direction"
            if role == "escalation_only" and not numeric_feature:
                raise PolicyError(f"rule {signal_id!r} needs a measured numeric zone feature")
            if aggregation != "current" and (
                window_count < 2 or thresholds is None
                or not numeric_feature
            ):
                raise PolicyError(f"rule {signal_id!r} needs sourced thresholds, a numeric zone feature and at least two windows")
            parsed.append(RuleDefinition(signal_id, feature, thresholds, source, aggregation, window_count, role, direction))
        return parsed

    def bind(self, descriptors: Iterable[ModelDescriptor]) -> "DecisionPolicy":
        bound = list(descriptors)
        refs = [descriptor.ref for descriptor in bound]
        if len(refs) != len(set(refs)):
            raise PolicyError("model descriptors contain duplicate model versions")

        eligible = [descriptor for descriptor in bound if self._descriptor_is_eligible(descriptor)]
        if len(eligible) > 1 and self.disagreement_rule is None:
            raise PolicyError("multiple eligible models require an explicit disagreement_rule")
        if eligible and self.precedence is None:
            raise PolicyError("eligible model evidence requires an explicit policy precedence")

        return DecisionPolicy(
            policy_id=self.ref.id,
            version=self.ref.version,
            owner=self.owner,
            approved_by=self.approved_by,
            assessment_status=self.assessment_status,
            allowed_quality_states=sorted(self.allowed_quality_states),
            accepted_label_spaces=self.accepted_label_spaces,
            rule_definitions=self.rule_definitions,
            precedence=self.precedence,
            disagreement_rule=self.disagreement_rule,
            persistence=self.persistence,
            sha256=self.sha256,
            descriptors=bound,
        )

    def assess(
        self,
        window: ZoneWindowFeatures,
        evidence: Sequence[ModelEvidence],
        *,
        history: Sequence[ZoneWindowFeatures] = (),
    ) -> PolicyDecision:
        temporal_reasons: List[ReasonCode] = []
        rules = evaluate_rule_signals(
            window, self.rule_definitions, history=history,
            allowed_quality_states=self.allowed_quality_states, temporal_reasons=temporal_reasons,
        )
        reasons: List[ReasonCode] = []

        for definition, signal in zip(self.rule_definitions, rules):
            if definition.role == "density_baseline" and signal.status != "OK":
                if WarningCode.NO_DETECTIONS.value in window.data_quality.warnings:
                    reasons.append(ReasonCode.FEATURE_INVALID)
                if window.values.get(definition.feature) is None or not reasons:
                    reasons.append(ReasonCode.PHYSICAL_DENSITY_UNAVAILABLE)
        if window.data_quality.state is DataQualityState.INVALID:
            reasons.append(ReasonCode.FEATURE_INVALID)
        elif window.data_quality.state.value not in self.allowed_quality_states:
            reasons.append(ReasonCode.FEATURE_STALE)
        if reasons:
            return self._insufficient(reasons, rules)
        if temporal_reasons:
            return self._insufficient(self._unique(temporal_reasons), rules)

        if self.precedence == "rules_only" and any(rule.aggregation != "current" for rule in self.rule_definitions):
            unavailable = [
                signal for definition, signal in zip(self.rule_definitions, rules)
                if definition.role != "escalation_only" and definition.thresholds is not None and signal.status != "OK"
            ]
            if unavailable:
                return self._insufficient([ReasonCode.FEATURE_INVALID], rules)

        eligible_evidence = [item for item in evidence if self._evidence_is_eligible(item)]
        rule_findings = [
            signal.finding
            for signal in rules
            if signal.status == "OK" and signal.finding is not None
        ]
        configured_rule_count = sum(1 for rule in self.rule_definitions if rule.thresholds is not None)

        selected_level: Optional[RiskLevel] = None
        contributors: List[ModelEvidence] = []

        if self.precedence == "model_only" and eligible_evidence:
            contributors = eligible_evidence
            predicted = [(item, self._predicted_level(item)) for item in eligible_evidence]
            levels = [level for _, level in predicted]
            if len(set(levels)) > 1:
                reasons.append(ReasonCode.MODEL_DISAGREEMENT)
                if self.disagreement_rule == "highest_severity":
                    selected_level = max(levels, key=self._severity_rank)
            else:
                selected_level = levels[0]
            if selected_level is not None:
                reasons.append(ReasonCode.MODEL_EVIDENCE_SELECTED)

        elif self.precedence == "rules_only" and rule_findings:
            selected_level = max(rule_findings, key=self._severity_rank)
            reasons.append(ReasonCode.POLICY_RULE_MATCHED)

        if selected_level is not None:
            statuses = [self.assessment_status]
            statuses.extend(item.validation_status for item in contributors)
            assessment_status = least_validated(*statuses)
            assessment = ZoneRiskAssessment(
                level=selected_level,
                assessment_status=assessment_status,
                reason_codes=self._unique(reasons),
                policy=self.ref,
                evidence_refs=[item.evidence_id for item in contributors],
            )
            return PolicyDecision(assessment=assessment, rule_signals=rules)

        if not eligible_evidence:
            reasons.append(ReasonCode.NO_ELIGIBLE_SEVERITY_EVIDENCE)
        if configured_rule_count == 0 or any(signal.status == "NOT_CONFIGURED" for signal in rules):
            reasons.append(ReasonCode.POLICY_THRESHOLDS_UNCONFIGURED)
        if any(item.inference_status is InferenceStatus.SCHEMA_MISMATCH for item in evidence):
            reasons.append(ReasonCode.SCHEMA_MISMATCH)
        if any(item.inference_status is InferenceStatus.INSUFFICIENT_DATA for item in evidence):
            reason = next((item.reason for item in evidence if item.inference_status is InferenceStatus.INSUFFICIENT_DATA), None)
            if reason == "WARMUP_INCOMPLETE":
                reasons.append(ReasonCode.WARMUP_INCOMPLETE)
            elif reason == "SEQUENCE_GAP":
                reasons.append(ReasonCode.SEQUENCE_GAP)
            elif reason == "FEATURE_INVALID":
                reasons.append(ReasonCode.FEATURE_INVALID)
        if not reasons:
            reasons.append(ReasonCode.NO_ELIGIBLE_SEVERITY_EVIDENCE)
        return self._insufficient(reasons, rules)

    def _descriptor_is_eligible(self, descriptor: ModelDescriptor) -> bool:
        settings = self.accepted_label_spaces.get(descriptor.label_space)
        if settings is None or not descriptor.eligible_for_severity:
            return False
        labels = set(descriptor.class_labels)
        legacy_labels = {RiskLevel.LOW.value, RiskLevel.MEDIUM.value, RiskLevel.HIGH.value}
        if labels not in (legacy_labels, {level.value for level in SEVERITY_LEVELS}):
            return False
        min_status = AssessmentStatus(settings["min_validation_status"])
        if ASSESSMENT_STATUS_ORDER.index(descriptor.validation_status) < ASSESSMENT_STATUS_ORDER.index(min_status):
            return False
        if settings["require_calibrated"] and not descriptor.calibration_status.startswith("CALIBRATED:"):
            return False
        return True

    def _evidence_is_eligible(self, evidence: ModelEvidence) -> bool:
        if evidence.inference_status is not InferenceStatus.OK:
            return False
        descriptor = next(
            (
                item
                for item in self._descriptors
                if item.model_id == evidence.model_id and item.model_version == evidence.model_version
            ),
            None,
        )
        if descriptor is None or not self._descriptor_is_eligible(descriptor):
            return False
        if evidence.label_space != descriptor.label_space or evidence.class_labels != descriptor.class_labels:
            return False
        return True

    @staticmethod
    def _predicted_level(evidence: ModelEvidence) -> RiskLevel:
        assert evidence.probabilities is not None
        label = max(evidence.class_labels, key=lambda item: evidence.probabilities[item])
        return RiskLevel(label)

    @staticmethod
    def _severity_rank(level: RiskLevel) -> int:
        return SEVERITY_LEVELS.index(level)

    @staticmethod
    def _unique(reasons: Sequence[ReasonCode]) -> List[ReasonCode]:
        return list(dict.fromkeys(reasons))

    def _insufficient(self, reasons: Sequence[ReasonCode], rules: Sequence[RuleSignal]) -> PolicyDecision:
        codes = self._unique(list(reasons) or [ReasonCode.NO_ELIGIBLE_SEVERITY_EVIDENCE])
        return PolicyDecision(
            assessment=ZoneRiskAssessment(
                level=RiskLevel.INSUFFICIENT_DATA,
                assessment_status=self.assessment_status,
                reason_codes=codes,
                policy=self.ref,
                evidence_refs=[],
            ),
            rule_signals=list(rules),
        )
