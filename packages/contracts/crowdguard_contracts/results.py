"""Result and artifact contracts (system-architecture.md §7.2-§7.3)."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .analysis import SourceMetadata, ZoneConfigRef
from .assessment import AssessmentStatus, PolicyRef, RiskLevel, RuleSignal, ZoneRiskAssessment
from .evidence import ModelDescriptor, ModelEvidence
from .features import DataQuality, FeatureSchema, FeatureValue, Window
from .monitor import CapacityOutlook


class ArtifactName(str, Enum):
    RESULTS_JSON = "results.json"
    FEATURES_CSV = "features.csv"
    ZONE_RISK_CSV = "zone_risk.csv"
    OVERLAY_MANIFEST = "overlay_manifest.json"
    ANNOTATED_VIDEO = "annotated.mp4"
    INCIDENT_CLIPS = "incident_clips.zip"
    MANIFEST = "manifest.json"


ARTIFACT_CONTENT_TYPES = {
    ArtifactName.RESULTS_JSON: "application/json",
    ArtifactName.FEATURES_CSV: "text/csv",
    ArtifactName.ZONE_RISK_CSV: "text/csv",
    ArtifactName.OVERLAY_MANIFEST: "application/json",
    ArtifactName.ANNOTATED_VIDEO: "video/mp4",
    ArtifactName.INCIDENT_CLIPS: "application/zip",
    ArtifactName.MANIFEST: "application/json",
}


class ArtifactLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: ArtifactName
    url: str
    expires_at: datetime


class FeatureBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_id: str
    schema_version: str
    values: Dict[str, FeatureValue]
    units: Dict[str, str] = Field(default_factory=dict)


class ZoneWindowResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_id: str
    run_id: str
    camera_id: str
    zone_id: str
    window: Window
    features: FeatureBlock
    data_quality: DataQuality
    rule_signals: List[RuleSignal] = Field(default_factory=list)
    model_evidence: List[ModelEvidence] = Field(default_factory=list)
    assessment: ZoneRiskAssessment
    capacity_outlook: Optional[CapacityOutlook] = None


class PolicyInfo(PolicyRef):
    assessment_status: AssessmentStatus
    sha256: str


class IncidentReviewUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=1)
    zone_id: str = Field(min_length=1)
    window_index: int = Field(ge=0)
    revision: int = Field(ge=0)
    status: Literal["open", "follow_up", "reviewed"]
    note: str = Field(max_length=500)


class IncidentReview(IncidentReviewUpdate):
    updated_at: Optional[datetime] = None


class ResultsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str = "results.v1"
    analysis_id: str
    run_id: str
    source: SourceMetadata
    zone_config: ZoneConfigRef
    feature_schema: FeatureSchema
    models: List[ModelDescriptor]
    policy: PolicyInfo
    windows: List[ZoneWindowResult]
    incident_clip_count: int = Field(default=0, ge=0)
    next_cursor: Optional[str] = None

    def escalations(self) -> list[ZoneWindowResult]:
        """Derive incidents from the full final run before any pagination."""
        rank = {RiskLevel.MEDIUM: 1, RiskLevel.HIGH: 2, RiskLevel.CRITICAL: 3}
        previous = {}
        events = []
        for row in sorted(self.windows, key=lambda w: (w.window.index, w.zone_id)):
            current = rank.get(row.assessment.level, 0)
            if current > previous.get(row.zone_id, 0):
                events.append(row)
            previous[row.zone_id] = current
        return events


class OverlayManifestEntry(BaseModel):
    """One contiguous frame range for one zone, as drawn on the annotated video."""

    model_config = ConfigDict(extra="forbid")
    zone_id: str
    frame_start: int = Field(ge=0)
    frame_end: int = Field(ge=0)  # inclusive
    window_index: Optional[int] = None
    level: RiskLevel
    assessment_status: AssessmentStatus
    palette_token: str


class OverlayManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str = "overlay_manifest.v1"
    analysis_id: str
    run_id: str
    fps: float
    frame_count: int
    entries: List[OverlayManifestEntry]
