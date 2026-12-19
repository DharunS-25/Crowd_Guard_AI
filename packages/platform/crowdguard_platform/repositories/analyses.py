"""Owner-scoped analysis records and compare-and-set state transitions."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from crowdguard_contracts.analysis import AnalysisStatus
from crowdguard_contracts.results import IncidentReviewUpdate

from ..db import Database
from ._common import ensure_owner, json_dump, json_load, row_dict, timestamp, value


class AnalysisRepository:
    def __init__(self, database: Database):
        self.database = database

    def create(
        self,
        *,
        owner_id: str,
        analysis_id: str,
        status: AnalysisStatus | str = AnalysisStatus.AWAITING_UPLOAD,
        stage: str | None = None,
        progress: float = 0.0,
        source: Any = None,
        zone_config_id: str | None = None,
        zone_config_version: int | None = None,
        created_at: datetime | str | None = None,
    ) -> bool:
        now = timestamp(created_at)
        with self.database.transaction() as connection:
            ensure_owner(connection, owner_id, now=now)
            cursor = connection.execute(
                """INSERT OR IGNORE INTO analyses
                   (analysis_id, owner_id, status, stage, progress, source_json,
                    zone_config_id, zone_config_version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (analysis_id, owner_id, value(status), stage, progress, json_dump(source),
                 zone_config_id, zone_config_version, now, now),
            )
            return cursor.rowcount == 1

    def get(self, *, owner_id: str, analysis_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM analyses WHERE owner_id = ? AND analysis_id = ?",
                (owner_id, analysis_id),
            ).fetchone()
        result = row_dict(row)
        if result is not None:
            result["source"] = json_load(result.pop("source_json"))
            result["error"] = json_load(result.pop("error_json"))
        return result

    def transition(
        self,
        *,
        owner_id: str,
        analysis_id: str,
        expected_status: AnalysisStatus | str,
        new_status: AnalysisStatus | str,
        stage: str | None = None,
        progress: float | None = None,
        source: Any = None,
        zone_config_id: str | None = None,
        zone_config_version: int | None = None,
        error: Any = None,
        updated_at: datetime | str | None = None,
    ) -> bool:
        assignments = ["status = ?", "updated_at = ?"]
        parameters: list[Any] = [value(new_status), timestamp(updated_at)]
        for column, item in (
            ("stage", stage),
            ("progress", progress),
            ("source_json", json_dump(source) if source is not None else None),
            ("zone_config_id", zone_config_id),
            ("zone_config_version", zone_config_version),
            ("error_json", json_dump(error) if error is not None else None),
        ):
            if item is not None:
                assignments.append(f"{column} = ?")
                parameters.append(item)
        parameters.extend([owner_id, analysis_id, value(expected_status)])
        with self.database.transaction() as connection:
            cursor = connection.execute(
                f"UPDATE analyses SET {', '.join(assignments)} "
                "WHERE owner_id = ? AND analysis_id = ? AND status = ?",
                parameters,
            )
            return cursor.rowcount == 1

    def list_for_owner(
        self,
        *,
        owner_id: str,
        limit: int = 100,
        offset: int = 0,
        status: AnalysisStatus | str | None = None,
    ) -> list[dict[str, Any]]:
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        conditions = ["owner_id = ?"]
        parameters: list[Any] = [owner_id]
        if status is not None:
            conditions.append("status = ?")
            parameters.append(value(status))
        parameters.extend([limit, offset])
        with self.database.connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM analyses WHERE {' AND '.join(conditions)} "
                "ORDER BY created_at DESC, analysis_id DESC LIMIT ? OFFSET ?",
                parameters,
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["source"] = json_load(item.pop("source_json"))
            item["error"] = json_load(item.pop("error_json"))
            results.append(item)
        return results

    def count_active(self, *, owner_id: str) -> int:
        active = (
            AnalysisStatus.AWAITING_UPLOAD.value,
            AnalysisStatus.VALIDATING.value,
            AnalysisStatus.READY.value,
            AnalysisStatus.QUEUED.value,
            AnalysisStatus.PROCESSING.value,
        )
        placeholders = ",".join("?" for _ in active)
        with self.database.connect() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM analyses WHERE owner_id=? AND status IN ({placeholders})",
                (owner_id, *active),
            ).fetchone()
        return int(row["count"])

    def list_expired(self, *, cutoff: datetime | str, limit: int = 100) -> list[dict[str, Any]]:
        """Return terminal analyses older than an injected retention cutoff."""

        if limit < 1:
            raise ValueError("limit must be positive")
        terminal = (
            AnalysisStatus.COMPLETED.value,
            AnalysisStatus.FAILED.value,
            AnalysisStatus.CANCELLED.value,
        )
        placeholders = ",".join("?" for _ in terminal)
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT owner_id, analysis_id, status, created_at FROM analyses
                    WHERE status IN ({placeholders}) AND created_at < ?
                    ORDER BY created_at, owner_id, analysis_id LIMIT ?""",
                (*terminal, timestamp(cutoff), limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete(self, *, owner_id: str, analysis_id: str) -> bool:
        """Delete one analysis and its FK-cascaded child rows; audit stays append-only."""

        with self.database.transaction(immediate=True) as connection:
            cursor = connection.execute(
                """DELETE FROM analyses WHERE owner_id=? AND analysis_id=?
                   AND status IN ('completed','failed','cancelled')""",
                (owner_id, analysis_id),
            )
            return cursor.rowcount == 1

    def delete_with_audit(self, *, owner_id: str, analysis_id: str, actor_id: str,
                          now: datetime | str | None = None) -> bool:
        when = timestamp(now)
        with self.database.transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT status FROM analyses WHERE owner_id=? AND analysis_id=?",
                (owner_id, analysis_id),
            ).fetchone()
            if row is None or row["status"] not in {
                AnalysisStatus.COMPLETED.value,
                AnalysisStatus.FAILED.value,
                AnalysisStatus.CANCELLED.value,
            }:
                return False
            connection.execute(
                """INSERT INTO audit_records
                   (owner_id, event_type, actor_id, target_type, target_id, details_json, occurred_at)
                   VALUES (?, 'analysis.delete', ?, 'analysis', ?, '{}', ?)""",
                (owner_id, actor_id, analysis_id, when),
            )
            connection.execute(
                "DELETE FROM analyses WHERE owner_id=? AND analysis_id=?",
                (owner_id, analysis_id),
            )
            return True

    def incident_reviews(self, *, owner_id: str, analysis_id: str, run_id: str) -> list[dict]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT r.run_id, r.zone_id, r.window_index, r.revision, r.status, r.note, r.updated_at
                   FROM incident_reviews r JOIN analyses a ON a.analysis_id=r.analysis_id
                   WHERE a.owner_id=? AND a.analysis_id=? AND a.result_run_id=r.run_id
                     AND r.run_id=? AND a.status='completed'""",
                (owner_id, analysis_id, run_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_incident_review(self, *, owner_id: str, analysis_id: str, update: IncidentReviewUpdate) -> dict | None:
        """Check run ownership and revision inside a single SQLite write transaction."""
        key = (analysis_id, update.run_id, update.zone_id, update.window_index)
        with self.database.transaction() as connection:
            active = connection.execute(
                """SELECT 1 FROM analyses WHERE owner_id=? AND analysis_id=?
                   AND result_run_id=? AND status='completed'""",
                (owner_id, analysis_id, update.run_id),
            ).fetchone()
            if not active:
                return None
            when = timestamp()
            if update.revision == 0:
                cursor = connection.execute(
                    """INSERT INTO incident_reviews
                       (analysis_id, run_id, zone_id, window_index, revision, status, note, updated_at)
                       VALUES (?, ?, ?, ?, 1, ?, ?, ?) ON CONFLICT DO NOTHING""",
                    (*key, update.status, update.note, when),
                )
            else:
                cursor = connection.execute(
                    """UPDATE incident_reviews SET status=?, note=?, updated_at=?, revision=revision+1
                       WHERE analysis_id=? AND run_id=? AND zone_id=? AND window_index=? AND revision=?""",
                    (update.status, update.note, when, *key, update.revision),
                )
            if cursor.rowcount != 1:
                return None
            return {**update.model_dump(), "revision": update.revision + 1, "updated_at": when}

    def queue(
        self,
        *,
        owner_id: str,
        analysis_id: str,
        zone_config_id: str,
        zone_config_version: int,
        job_id: str,
        now: datetime | str | None = None,
    ) -> bool:
        """CAS ready→queued and persist its job plus audit event atomically."""

        when = timestamp(now)
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE analyses SET status='queued', stage='queued', progress=0,
                   zone_config_id=?, zone_config_version=?, error_json=NULL, updated_at=?
                   WHERE owner_id=? AND analysis_id=? AND status='ready'""",
                (zone_config_id, zone_config_version, when, owner_id, analysis_id),
            )
            if cursor.rowcount != 1:
                return False
            connection.execute(
                """INSERT INTO jobs
                   (job_id, owner_id, analysis_id, job_type, status, payload_json,
                    attempts, max_attempts, available_at, created_at, updated_at)
                   VALUES (?, ?, ?, 'analyze', 'queued', ?, 0, 3, ?, ?, ?)""",
                (job_id, owner_id, analysis_id, json_dump({"zone_config_id": zone_config_id,
                                                           "zone_config_version": zone_config_version}),
                 when, when, when),
            )
            connection.execute(
                """INSERT INTO audit_records
                   (owner_id, event_type, actor_id, target_type, target_id, details_json, occurred_at)
                   VALUES (?, 'analysis.start', ?, 'analysis', ?, ?, ?)""",
                (owner_id, owner_id, analysis_id,
                 json_dump({"job_id": job_id, "zone_config_id": zone_config_id,
                            "zone_config_version": zone_config_version}), when),
            )
            return True

    def cancel(self, *, owner_id: str, analysis_id: str, now: datetime | str | None = None) -> bool:
        """Mark a nonterminal analysis cancelled and fence any queued job."""

        when = timestamp(now)
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE analyses SET status='cancelled', stage='cancelled', updated_at=?
                   WHERE owner_id=? AND analysis_id=?
                     AND status IN ('awaiting_upload','validating','ready','queued','processing')""",
                (when, owner_id, analysis_id),
            )
            if cursor.rowcount != 1:
                return False
            connection.execute(
                """UPDATE jobs SET status='cancelled', lease_owner=NULL, lease_expires_at=NULL,
                   error_json=NULL, updated_at=?
                   WHERE owner_id=? AND analysis_id=? AND status='queued'""",
                (when, owner_id, analysis_id),
            )
            connection.execute(
                """INSERT INTO audit_records
                   (owner_id, event_type, actor_id, target_type, target_id, details_json, occurred_at)
                   VALUES (?, 'analysis.cancel', ?, 'analysis', ?, '{}', ?)""",
                (owner_id, owner_id, analysis_id, when),
            )
            return True
