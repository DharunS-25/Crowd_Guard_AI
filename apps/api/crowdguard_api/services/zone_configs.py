"""Versioned, owner-scoped zone configuration operations."""

from __future__ import annotations

import uuid

from crowdguard_contracts.analysis import ZoneConfigCreate
from crowdguard_contracts.errors import ApiError, ErrorCode


class ZoneConfigServiceError(Exception):
    def __init__(self, code: ErrorCode, message: str, *, status_code: int):
        super().__init__(message)
        self.error = ApiError(code=code, message=message)
        self.status_code = status_code


class ZoneConfigService:
    def __init__(self, *, zones):
        self.zones = zones

    def create(self, *, owner_id: str, request: ZoneConfigCreate):
        return self.zones.create(
            owner_id=owner_id,
            config_id=f"zc_{uuid.uuid4().hex}",
            config=request,
        )

    def list(self, *, owner_id: str, limit: int = 50, offset: int = 0):
        if not 1 <= limit <= 200 or offset < 0:
            raise ZoneConfigServiceError(ErrorCode.VALIDATION_ERROR, "Invalid zone configuration page", status_code=422)
        return self.zones.list_for_owner(owner_id=owner_id, limit=limit, offset=offset)

    def get(self, *, owner_id: str, config_id: str, version: int | None = None):
        latest = self.zones.get(owner_id=owner_id, config_id=config_id)
        if latest is None:
            raise ZoneConfigServiceError(ErrorCode.NOT_FOUND, "Zone configuration was not found", status_code=404)
        if version is not None and version < 1:
            raise ZoneConfigServiceError(ErrorCode.VALIDATION_ERROR, "Version must be positive", status_code=422)
        result = latest if version is None else self.zones.get(owner_id=owner_id, config_id=config_id, version=version)
        if result is None:
            raise ZoneConfigServiceError(ErrorCode.NOT_FOUND, "Zone configuration was not found", status_code=404)
        return result
