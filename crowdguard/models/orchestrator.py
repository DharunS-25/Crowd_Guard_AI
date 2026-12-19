"""Build adapter-specific sequences and isolate model results per window."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple

from crowdguard_contracts.evidence import InferenceStatus, ModelEvidence
from crowdguard_contracts.features import (
    DataQuality,
    DataQualityState,
    FeatureSchema,
    ZoneWindowFeatures,
)

from .base import FeatureSequence, ModelAdapter
from .registry import ModelRegistry

WindowKey = Tuple[str, int]


@dataclass(frozen=True)
class ProjectionProducer:
    """Project same-named source features into one model's exact schema."""

    feature_schema: FeatureSchema

    @property
    def schema(self) -> FeatureSchema:
        return self.feature_schema

    def produce(self, windows: Sequence[ZoneWindowFeatures]) -> FeatureSequence:
        if not windows:
            raise ValueError("cannot produce a feature sequence from no windows")
        ordered = sorted(windows, key=lambda item: (item.window.index, item.window.start_s))
        camera_ids = {item.camera_id for item in ordered}
        zone_ids = {item.zone_id for item in ordered}
        if len(camera_ids) != 1 or len(zone_ids) != 1:
            raise ValueError("a feature sequence must contain exactly one camera and one zone")

        missing = [
            column
            for column in self.feature_schema.columns
            if any(column not in item.values for item in ordered)
        ]
        if missing:
            raise ValueError(f"source feature rows are missing schema columns: {missing}")

        return FeatureSequence(
            camera_id=ordered[-1].camera_id,
            zone_id=ordered[-1].zone_id,
            target_window=ordered[-1].window,
            feature_schema=self.feature_schema,
            columns=list(self.feature_schema.columns),
            rows=[[item.values[column] for column in self.feature_schema.columns] for item in ordered],
            source_windows=[item.window for item in ordered],
            row_quality=[item.data_quality for item in ordered],
        )


class Orchestrator:
    """Run all configured adapters for each zone/window.

    The current analysis contract is a single video/camera, so the returned
    mapping is keyed by ``(zone_id, window.index)``. Each value keeps one
    ModelEvidence record per adapter, including warm-up and failure evidence.
    """

    def __init__(self, adapters: Iterable[ModelAdapter], producers: Iterable[ProjectionProducer] = ()):
        self.registry = ModelRegistry(adapters)
        self.producers = list(producers)
        self._producer_by_ref = {producer.schema.ref: producer for producer in self.producers}

    def run(self, windows: Iterable[ZoneWindowFeatures]) -> Dict[WindowKey, List[ModelEvidence]]:
        ordered = sorted(windows, key=lambda item: (item.camera_id, item.zone_id, item.window.index))
        evidence_by_window: Dict[WindowKey, List[ModelEvidence]] = {
            (item.zone_id, item.window.index): [] for item in ordered
        }
        grouped: Dict[Tuple[str, str], List[ZoneWindowFeatures]] = {}
        for item in ordered:
            grouped.setdefault((item.camera_id, item.zone_id), []).append(item)

        for adapter in self.registry.adapters:
            descriptor = adapter.descriptor()
            producer = self._producer_by_ref.get(descriptor.feature_schema.ref)
            for group_rows in grouped.values():
                if producer is None:
                    for window in group_rows:
                        key = (window.zone_id, window.window.index)
                        evidence_by_window[key].append(
                            self._failure_evidence(
                                descriptor.model_id,
                                descriptor.model_version,
                                descriptor.label_space,
                                descriptor.class_labels,
                                window,
                                descriptor.calibration_status,
                                descriptor.validation_status,
                                InferenceStatus.SKIPPED_INELIGIBLE,
                                "NO_FEATURE_PRODUCER_FOR_SCHEMA",
                            )
                        )
                    continue

                # Project only the declared receptive field. Rebuilding the
                # entire prefix per window makes long recordings quadratic.
                history = deque(maxlen=descriptor.sequence_length)
                for window in group_rows:
                    history.append(window)
                    key = (window.zone_id, window.window.index)
                    try:
                        sequence = producer.produce(tuple(history))
                        result = adapter.predict(sequence)
                        # Prevent a broken adapter from contaminating a different window.
                        if (
                            result.camera_id != window.camera_id
                            or result.zone_id != window.zone_id
                            or result.window != window.window
                            or result.model_id != descriptor.model_id
                        ):
                            result = self._failure_evidence(
                                descriptor.model_id,
                                descriptor.model_version,
                                descriptor.label_space,
                                descriptor.class_labels,
                                window,
                                descriptor.calibration_status,
                                descriptor.validation_status,
                                InferenceStatus.ERROR,
                                "MODEL_ERROR",
                            )
                    except Exception:
                        result = self._failure_evidence(
                            descriptor.model_id,
                            descriptor.model_version,
                            descriptor.label_space,
                            descriptor.class_labels,
                            window,
                            descriptor.calibration_status,
                            descriptor.validation_status,
                            InferenceStatus.ERROR,
                            "MODEL_ERROR",
                        )
                    evidence_by_window[key].append(result)
        return evidence_by_window

    @staticmethod
    def _failure_evidence(
        model_id: str,
        model_version: str,
        label_space: str,
        class_labels: Sequence[str],
        window: ZoneWindowFeatures,
        calibration_status: str,
        validation_status,
        status: InferenceStatus,
        reason: str,
    ) -> ModelEvidence:
        return ModelEvidence(
            evidence_id=f"{model_id}@{model_version}/{window.zone_id}/{window.window.index}",
            model_id=model_id,
            model_version=model_version,
            label_space=label_space,
            class_labels=list(class_labels),
            camera_id=window.camera_id,
            zone_id=window.zone_id,
            window=window.window,
            inference_status=status,
            probabilities=None,
            data_quality=window.data_quality,
            calibration_status=calibration_status,
            validation_status=validation_status,
            reason=reason,
        )
