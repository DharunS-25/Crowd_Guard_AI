"""Validation and canonical serialization helpers for venue zone configs."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from crowdguard_contracts.analysis import ZoneConfigCreate


def validate_zone_config(value: ZoneConfigCreate | Mapping[str, Any]) -> ZoneConfigCreate:
    """Use the shared contract for range, geometry, capacity, and ID checks."""

    if isinstance(value, ZoneConfigCreate):
        return value
    return ZoneConfigCreate.model_validate(value)


def canonical_zone_config(config: ZoneConfigCreate) -> tuple[str, str]:
    # Preserve historical config hashes, including existing null fields on zones.
    exclude = {"camera_reference"} if config.camera_reference is None else set()
    payload = json.dumps(config.model_dump(mode="json", exclude=exclude),
                         sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return payload, hashlib.sha256(payload.encode("utf-8")).hexdigest()
