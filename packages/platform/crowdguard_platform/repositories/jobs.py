"""SQLite queue with atomic worker leases and owner-scoped compare-and-set."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..db import Database
from ._common import ensure_owner, json_dump, json_load, row_dict, timestamp


class JobRepository:
    def __init__(self, database: Database):
        self.database = database

    def enqueue(
        self,
        *,
        owner_id: str,
        job_id: str,
        analysis_id: str,
        job_type: str,
        payload: dict[str, Any] | None = None,
        available_at: datetime | str | None = None,
        max_attempts: int = 3,
        created_at: datetime | str | None = None,
    ) -> bool:
        now = timestamp(created_at)
        with self.database.transaction() as connection:
            ensure_owner(connection, owner_id, now=now)
            cursor = connection.execute(
                """INSERT OR IGNORE INTO jobs
                   (job_id, owner_id, analysis_id, job_type, payload_json, max_attempts,
                    available_at, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, owner_id, analysis_id, job_type, json_dump(payload or {}), max_attempts,
                 timestamp(available_at or created_at), now, now),
            )
            return cursor.rowcount == 1

    def claim_next(
        self,
        *,
        owner_id: str,
        worker_id: str,
        lease_seconds: float,
        now: datetime | str | None = None,
        job_types: tuple[str, ...] | None = None,
    ) -> dict[str, Any] | None:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        if job_types == ():
            return None
        type_filter = "" if job_types is None else " AND job_type IN (" + ",".join("?" for _ in job_types) + ")"
        now_text = timestamp(now)
        now_dt = datetime.fromisoformat(now_text.replace("Z", "+00:00"))
        expires = timestamp(now_dt + timedelta(seconds=lease_seconds))
        with self.database.transaction(immediate=True) as connection:
            # Jobs whose final attempt expired cannot be claimed again.
            expired = connection.execute(
                """UPDATE jobs SET status='failed', lease_owner=NULL, lease_expires_at=NULL,
                   error_json='{"code":"WORKER_LEASE_EXPIRED"}', updated_at=?
                   WHERE owner_id=? AND status IN ('queued','running') AND attempts >= max_attempts
                     AND (status='queued' OR lease_expires_at <= ?)""" + type_filter
                + " RETURNING analysis_id, job_type",
                (now_text, owner_id, now_text, *(job_types or ())),
            ).fetchall()
            for job in expired:
                self._fail_pending_analysis(connection, owner_id, job, now_text, {"code": "WORKER_LEASE_EXPIRED"})
            row = connection.execute(
                """SELECT job_id FROM jobs
                   WHERE owner_id=? AND attempts < max_attempts AND available_at <= ?
                     AND (status='queued' OR (status='running' AND lease_expires_at <= ?))
                   """ + type_filter + " ORDER BY available_at, created_at, job_id LIMIT 1",
                (owner_id, now_text, now_text, *(job_types or ())),
            ).fetchone()
            if row is None:
                return None
            job_id = row["job_id"]
            changed = connection.execute(
                """UPDATE jobs SET status='running', attempts=attempts+1, lease_owner=?,
                   lease_expires_at=?, heartbeat_at=?, updated_at=?
                   WHERE owner_id=? AND job_id=? AND attempts < max_attempts
                     AND (status='queued' OR (status='running' AND lease_expires_at <= ?))""",
                (worker_id, expires, now_text, now_text, owner_id, job_id, now_text),
            )
            if changed.rowcount != 1:
                return None
            claimed = connection.execute(
                "SELECT * FROM jobs WHERE owner_id=? AND job_id=?", (owner_id, job_id)
            ).fetchone()
        return self._decode(claimed)

    def heartbeat(
        self,
        *,
        owner_id: str,
        job_id: str,
        worker_id: str,
        lease_seconds: float,
        now: datetime | str | None = None,
    ) -> bool:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now_text = timestamp(now)
        now_dt = datetime.fromisoformat(now_text.replace("Z", "+00:00"))
        expires = timestamp(now_dt + timedelta(seconds=lease_seconds))
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE jobs SET lease_expires_at=?, heartbeat_at=?, updated_at=?
                   WHERE owner_id=? AND job_id=? AND status='running' AND lease_owner=?
                     AND lease_expires_at > ?""",
                (expires, now_text, now_text, owner_id, job_id, worker_id, now_text),
            )
            return cursor.rowcount == 1

    def release(
        self,
        *,
        owner_id: str,
        job_id: str,
        worker_id: str,
        retry: bool,
        now: datetime | str | None = None,
        available_at: datetime | str | None = None,
        error: Any = None,
        terminal_status: str = "completed",
    ) -> bool:
        if terminal_status not in {"completed", "failed", "cancelled"}:
            raise ValueError("terminal_status must be completed, failed, or cancelled")
        now_text = timestamp(now)
        next_status = "queued" if retry else terminal_status
        next_available = timestamp(available_at or now_text) if retry else timestamp(available_at or now_text)
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE jobs SET status=?, available_at=?, lease_owner=NULL, lease_expires_at=NULL,
                   error_json=?, updated_at=?
                   WHERE owner_id=? AND job_id=? AND status='running' AND lease_owner=?
                     AND lease_expires_at > ?""",
                (next_status, next_available, json_dump(error), now_text,
                 owner_id, job_id, worker_id, now_text),
            )
            if cursor.rowcount != 1:
                return False
            if next_status == "failed":
                job = connection.execute(
                    "SELECT analysis_id, job_type FROM jobs WHERE owner_id=? AND job_id=?",
                    (owner_id, job_id),
                ).fetchone()
                self._fail_pending_analysis(connection, owner_id, job, now_text, error or {"code": "PROCESSING_FAILED"})
            return True

    def get(self, *, owner_id: str, job_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE owner_id=? AND job_id=?", (owner_id, job_id)
            ).fetchone()
        return self._decode(row)

    @staticmethod
    def _fail_pending_analysis(connection, owner_id, job, now, error):
        states = ("validating", "validating") if job["job_type"] == "validate_upload" else ("queued", "processing")
        connection.execute(
            """UPDATE analyses SET status='failed', error_json=?, updated_at=?
               WHERE owner_id=? AND analysis_id=? AND status IN (?, ?)""",
            (json_dump(error), now, owner_id, job["analysis_id"], *states),
        )

    @staticmethod
    def _decode(row) -> dict[str, Any] | None:
        record = row_dict(row)
        if record is not None:
            record["payload"] = json_load(record.pop("payload_json"))
            record["error"] = json_load(record.pop("error_json"))
        return record
