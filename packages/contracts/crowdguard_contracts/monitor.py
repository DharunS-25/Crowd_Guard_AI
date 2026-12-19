"""Transient, owner-scoped worker previews. Never published as result artifacts."""
from typing import Literal
from pydantic import BaseModel, Field
from .assessment import RiskLevel


class CapacityOutlook(BaseModel):
    """Experimental arithmetic projection in source-video seconds."""

    version: Literal["capacity.v1"] = "capacity.v1"
    state: Literal["missing_limit", "unreliable", "warming_up", "at_limit", "no_projection", "approaching"]
    eta_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    horizon_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    rate_per_s: float | None = Field(default=None, allow_inf_nan=False)
    rising_pairs: int | None = Field(default=None, ge=0, le=6)


class LiveZone(BaseModel):
    zone_id: str
    level: RiskLevel
    people: int
    capacity: int | None
    density: float | None
    reasons: list[str]
    capacity_outlook: CapacityOutlook | None = None


class LiveEvent(BaseModel):
    sequence: int
    zone_id: str
    level: RiskLevel
    end_s: float
    # Optional for snapshots created before the alert detail upgrade.
    previous_level: RiskLevel | None = None
    people: int | None = None
    density: float | None = None
    capacity: int | None = None
    matched_signals: list[str] = Field(default_factory=list)
    emitted_at_ms: int | None = None


class LiveSnapshot(BaseModel):
    run_id: str
    policy: str
    frame_s: float
    window_end_s: float | None
    jpeg: str
    zones: list[LiveZone]
    events: list[LiveEvent]
    server_time_ms: int | None = None


class LiveJob(BaseModel):
    analysis_id: str
    display_name: str
    stage: str
    progress: float
    lease_active: bool
    snapshot: LiveSnapshot | None


class LiveMonitor(BaseModel):
    jobs: list[LiveJob]
    queued: int
