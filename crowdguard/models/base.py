"""Common contracts and validation for model adapters.

Adapters consume schema-ordered temporal features and always return one
ModelEvidence record, including when validation or inference fails.
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass
from numbers import Real
from pathlib import Path
from typing import Dict, List, Optional, Protocol, Sequence, Tuple

from crowdguard_contracts.assessment import AssessmentStatus
from crowdguard_contracts.evidence import (
    EvidenceInput,
    InferenceStatus,
    ModelDescriptor,
    ModelEvidence,
    Sampling,
)
from crowdguard_contracts.features import (
    DataQuality,
    DataQualityState,
    FeatureSchema,
    FeatureValue,
    Window,
)


class InferenceError(RuntimeError):
    """Expected model execution failure; it is surfaced as evidence, not raised."""


@dataclass(frozen=True)
class FeatureSequence:
    """One zone's ordered feature rows ending at ``target_window``."""

    camera_id: str
    zone_id: str
    target_window: Window
    feature_schema: FeatureSchema
    columns: List[str]
    rows: List[List[FeatureValue]]
    source_windows: List[Window]
    row_quality: List[DataQuality]


class ModelAdapter(Protocol):
    def descriptor(self) -> ModelDescriptor: ...

    def predict(self, seq: FeatureSequence) -> ModelEvidence: ...


def sha256_file(path: Path | str) -> str:
    """Return a streaming SHA-256 digest for a model or scaler artifact."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as artifact:
        for block in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class BaseAdapter:
    """Validate a temporal sequence, run one model, and return typed evidence.

    Concrete adapters implement only ``_infer``. Artifact loading remains a
    separate, explicit concern; ``require_artifact`` pins the bytes before the
    adapter is allowed to infer.
    """

    def __init__(self, descriptor: ModelDescriptor):
        self._descriptor = descriptor
        self._required_artifact: Optional[Tuple[Path, str]] = None

    def descriptor(self) -> ModelDescriptor:
        return self._descriptor

    def require_artifact(self, path: Path | str, expected_sha256: str) -> None:
        expected = expected_sha256.lower()
        if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
            raise ValueError("expected_sha256 must be a 64-character hex digest")
        self._required_artifact = (Path(path), expected)

    def predict(self, seq: FeatureSequence) -> ModelEvidence:
        started = time.perf_counter()
        descriptor = self._descriptor

        artifact_failure = self._artifact_failure()
        if artifact_failure is not None:
            return self._evidence(
                seq,
                InferenceStatus.MODEL_UNAVAILABLE,
                artifact_failure,
                started=started,
            )

        if (
            seq.feature_schema.ref != descriptor.feature_schema.ref
            or seq.feature_schema.columns != descriptor.feature_schema.columns
            or seq.columns != descriptor.feature_schema.columns
        ):
            return self._evidence(
                seq,
                InferenceStatus.SCHEMA_MISMATCH,
                "SCHEMA_MISMATCH",
                started=started,
            )

        if not self._sequence_structure_valid(seq):
            return self._evidence(
                seq,
                InferenceStatus.SCHEMA_MISMATCH,
                "SCHEMA_MISMATCH",
                started=started,
            )

        if len(seq.rows) < descriptor.sequence_length:
            return self._evidence(
                seq,
                InferenceStatus.INSUFFICIENT_DATA,
                "WARMUP_INCOMPLETE",
                started=started,
            )

        rows = seq.rows[-descriptor.sequence_length :]
        windows = seq.source_windows[-descriptor.sequence_length :]
        qualities = seq.row_quality[-descriptor.sequence_length :]

        if any(not self._quality_valid(quality) for quality in qualities):
            return self._evidence(
                seq,
                InferenceStatus.INSUFFICIENT_DATA,
                "FEATURE_INVALID",
                started=started,
            )

        if any(not self._row_values_valid(row, len(descriptor.feature_schema.columns)) for row in rows):
            return self._evidence(
                seq,
                InferenceStatus.INSUFFICIENT_DATA,
                "FEATURE_INVALID",
                started=started,
            )

        if not self._sampling_is_contiguous(windows):
            return self._evidence(
                seq,
                InferenceStatus.INSUFFICIENT_DATA,
                "SEQUENCE_GAP",
                started=started,
            )

        model_seq = FeatureSequence(
            camera_id=seq.camera_id,
            zone_id=seq.zone_id,
            target_window=seq.target_window,
            feature_schema=seq.feature_schema,
            columns=list(seq.columns),
            rows=rows,
            source_windows=windows,
            row_quality=qualities,
        )
        try:
            probabilities = self._infer(model_seq)
            evidence = self._evidence(
                seq,
                InferenceStatus.OK,
                None,
                probabilities=probabilities,
                started=started,
                rows_used=len(rows),
                input_windows=windows,
            )
            # Constructing ModelEvidence validates the probability contract.
            return evidence
        except Exception:
            return self._evidence(
                seq,
                InferenceStatus.ERROR,
                "MODEL_ERROR",
                started=started,
            )

    def _infer(self, seq: FeatureSequence) -> Dict[str, float]:
        raise NotImplementedError

    @staticmethod
    def _quality_valid(quality: DataQuality) -> bool:
        return quality.state is not DataQualityState.INVALID

    def _artifact_failure(self) -> Optional[str]:
        if self._required_artifact is None:
            return None
        path, expected = self._required_artifact
        try:
            if not path.is_file() or sha256_file(path) != expected:
                return "ARTIFACT_NOT_FOUND_OR_HASH_MISMATCH"
        except OSError:
            return "ARTIFACT_NOT_FOUND_OR_HASH_MISMATCH"
        return None

    @staticmethod
    def _sequence_structure_valid(seq: FeatureSequence) -> bool:
        count = len(seq.rows)
        return (
            count > 0
            and len(seq.source_windows) == count
            and len(seq.row_quality) == count
            and seq.source_windows[-1] == seq.target_window
        )

    @staticmethod
    def _row_values_valid(row: Sequence[FeatureValue], expected_columns: int) -> bool:
        if len(row) != expected_columns:
            return False
        for value in row:
            if not isinstance(value, Real) or isinstance(value, bool):
                return False
            if not math.isfinite(float(value)):
                return False
        return True

    def _sampling_is_contiguous(self, windows: Sequence[Window]) -> bool:
        sampling = self._descriptor.sampling
        for previous, current in zip(windows, windows[1:]):
            if sampling.unit == "window":
                step = current.end_s - previous.end_s
            else:
                step = float(current.index - previous.index)
            if not math.isclose(step, sampling.step, rel_tol=1e-6, abs_tol=1e-6):
                return False
        return True

    def _evidence(
        self,
        seq: FeatureSequence,
        status: InferenceStatus,
        reason: Optional[str],
        *,
        probabilities: Optional[Dict[str, float]] = None,
        started: float,
        rows_used: int = 0,
        input_windows: Optional[Sequence[Window]] = None,
    ) -> ModelEvidence:
        descriptor = self._descriptor
        quality = seq.row_quality[-1] if seq.row_quality else DataQuality(state=DataQualityState.INVALID)
        input_info = None
        if rows_used and input_windows:
            input_info = EvidenceInput(
                feature_schema=seq.feature_schema.ref,
                rows_used=rows_used,
                first_row_s=input_windows[0].start_s,
                last_row_s=input_windows[-1].end_s,
            )
        return ModelEvidence(
            evidence_id=f"{descriptor.ref}/{seq.zone_id}/{seq.target_window.index}",
            model_id=descriptor.model_id,
            model_version=descriptor.model_version,
            label_space=descriptor.label_space,
            class_labels=list(descriptor.class_labels),
            camera_id=seq.camera_id,
            zone_id=seq.zone_id,
            window=seq.target_window,
            input=input_info,
            inference_status=status,
            probabilities=probabilities,
            data_quality=quality,
            calibration_status=descriptor.calibration_status,
            validation_status=descriptor.validation_status,
            reason=reason,
            latency_ms=max(0.0, (time.perf_counter() - started) * 1000),
        )


class CountTrendAdapter(BaseAdapter):
    """Fit a small Markov model from each zone's last six complete counts.

    The evidence belongs to the last input window. Its target is the change
    between that window's final count and the next window's final count.
    There are no shared fitted weights or persistent state between calls.
    """

    def __init__(self, step_s: float):
        # The implementation is the entire model artifact. Sampling is recorded
        # separately because the frame-aligned interval depends on source FPS.
        digest = sha256_file(__file__)
        super().__init__(ModelDescriptor(
            model_id="crowdguard-count-trend",
            model_version=f"sha256:{digest}",
            artifact_sha256=digest,
            task="next_window_count_direction",
            label_space="count_direction_v1",
            class_labels=["FALLING", "UNCHANGED", "RISING"],
            feature_schema=FeatureSchema(
                id="tracked_count", version="1.0.0",
                columns=["people_count_end"], units={"people_count_end": "persons"},
            ),
            sequence_length=6,
            sampling=Sampling(unit="window", step=step_s),
            scope="zone",
            validation_status=AssessmentStatus.EXPERIMENTAL,
            eligible_for_severity=False,
        ))

    @staticmethod
    def _quality_valid(quality: DataQuality) -> bool:
        return (
            quality.state is DataQualityState.OK
            and not {"NO_DETECTIONS", "FPS_FALLBACK_USED", "FRAMES_DROPPED"}.intersection(quality.warnings)
            and (quality.frames_expected is None or
                 quality.frames_expected == quality.frames_decoded > 0)
        )

    @staticmethod
    def _row_values_valid(row: Sequence[FeatureValue], expected_columns: int) -> bool:
        return (BaseAdapter._row_values_valid(row, expected_columns)
                and float(row[0]).is_integer() and row[0] >= 0)

    def _sampling_is_contiguous(self, windows: Sequence[Window]) -> bool:
        step = self.descriptor().sampling.step
        return all(math.isclose(w.end_s - w.start_s, step, abs_tol=1e-6) for w in windows) and all(
            a.index + 1 == b.index and abs(a.end_s - b.start_s) <= 1e-6
            for a, b in zip(windows, windows[1:])
        )

    def _infer(self, seq: FeatureSequence) -> Dict[str, float]:
        counts = [row[0] for row in seq.rows]
        labels = self.descriptor().class_labels
        changes = [labels[1 + (b > a) - (b < a)] for a, b in zip(counts, counts[1:])]
        # A Laplace-smoothed marginal supplies one prior observation. Update
        # it with the transitions that previously followed the current state.
        prior = {label: (1 + changes.count(label)) / (len(changes) + len(labels)) for label in labels}
        successors = [b for a, b in zip(changes, changes[1:]) if a == changes[-1]]
        return {label: (prior[label] + successors.count(label)) / (1 + len(successors))
                for label in labels}
