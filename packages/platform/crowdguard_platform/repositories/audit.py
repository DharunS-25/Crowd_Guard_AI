"""Append-only, owner-scoped audit records."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..db import Database
from ._common import ensure_owner, json_dump, json_load, timestamp


class AuditRepository:
    def __init__(self, database: Database):
        self.database = database

    def append(
        self,
        *,
        owner_id: str,
        event_type: str,
        actor_id: str,
        target_type: str,
        target_id: str,
        details: dict[str, Any],
        occurred_at: datetime | str | None = None,
    ) -> int:
        when = timestamp(occurred_at)
        with self.database.transaction() as connection:
            ensure_owner(connection, owner_id, now=when)
            cursor = connection.execute(
                """INSERT INTO audit_records
                   (owner_id, event_type, actor_id, target_type, target_id, details_json, occurred_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (owner_id, event_type, actor_id, target_type, target_id, json_dump(details) or "{}", when),
            )
            return int(cursor.lastrowid)

    def list_for_owner(self, *, owner_id: str, limit: int = 100, before_id: int | None = None) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be positive")
        sql = "SELECT * FROM audit_records WHERE owner_id=?"
        parameters: list[Any] = [owner_id]
        if before_id is not None:
            sql += " AND audit_id < ?"
            parameters.append(before_id)
        sql += " ORDER BY audit_id DESC LIMIT ?"
        parameters.append(limit)
        with self.database.connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        records = []
        for row in rows:
            item = dict(row)
            item["details"] = json_load(item.pop("details_json"))
            records.append(item)
        return records

    def count_events_since(
        self, *, owner_id: str, event_type: str, since: datetime | str,
    ) -> int:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM audit_records "
                "WHERE owner_id=? AND event_type=? AND occurred_at>=?",
                (owner_id, event_type, timestamp(since)),
            ).fetchone()
        return int(row["count"])
