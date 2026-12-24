"""Versioned, owner-scoped zone configuration storage."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from crowdguard_contracts.analysis import ZoneConfigCreate, ZoneConfigResponse

from ..db import Database
from ..zone_configs import canonical_zone_config, validate_zone_config
from ._common import ensure_owner, timestamp


class ZoneConfigRepository:
    def __init__(self, database: Database):
        self.database = database

    def create(
        self,
        *,
        owner_id: str,
        config_id: str,
        config: ZoneConfigCreate | Mapping[str, Any],
        created_at: datetime | str | None = None,
    ) -> ZoneConfigResponse:
        validated = validate_zone_config(config)
        config_json, digest = canonical_zone_config(validated)
        now = timestamp(created_at)
        with self.database.transaction() as connection:
            ensure_owner(connection, owner_id, now=now)
            row = connection.execute(
                "SELECT COALESCE(MAX(version), 0) AS latest FROM zone_configs "
                "WHERE owner_id=? AND config_id=?",
                (owner_id, config_id),
            ).fetchone()
            version = int(row["latest"]) + 1
            connection.execute(
                """INSERT INTO zone_configs
                   (owner_id, config_id, version, name, camera_id, sha256, config_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (owner_id, config_id, version, validated.name, validated.camera_id, digest, config_json, now),
            )
        return self._response(config_id, version, digest, config_json, now)

    def get(self, *, owner_id: str, config_id: str, version: int | None = None) -> ZoneConfigResponse | None:
        with self.database.connect() as connection:
            if version is None:
                row = connection.execute(
                    "SELECT * FROM zone_configs WHERE owner_id=? AND config_id=? "
                    "ORDER BY version DESC LIMIT 1", (owner_id, config_id),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM zone_configs WHERE owner_id=? AND config_id=? AND version=?",
                    (owner_id, config_id, version),
                ).fetchone()
        if row is None:
            return None
        return self._response(row["config_id"], row["version"], row["sha256"], row["config_json"], row["created_at"])

    def list_for_owner(self, *, owner_id: str, limit: int = 50, offset: int = 0) -> list[ZoneConfigResponse]:
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT config_id, version, sha256, config_json, created_at
                   FROM zone_configs AS current
                   WHERE owner_id=? AND version=(
                     SELECT MAX(version) FROM zone_configs AS latest
                     WHERE latest.owner_id=current.owner_id AND latest.config_id=current.config_id
                   )
                   ORDER BY config_id LIMIT ? OFFSET ?""",
                (owner_id, limit, offset),
            ).fetchall()
        return [
            self._response(row["config_id"], row["version"], row["sha256"], row["config_json"], row["created_at"])
            for row in rows
        ]

    @staticmethod
    def _response(config_id: str, version: int, digest: str, config_json: str, created_at: str) -> ZoneConfigResponse:
        import json

        payload = json.loads(config_json)
        return ZoneConfigResponse(
            **payload,
            id=config_id,
            version=version,
            sha256=digest,
            created_at=created_at,
        )
