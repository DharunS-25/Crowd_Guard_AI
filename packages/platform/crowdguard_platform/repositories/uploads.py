"""Owner-scoped upload sessions; S3 internals stay in repository records only."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from crowdguard_contracts.upload import UploadSessionState, UploadStrategy

from ..db import Database
from ._common import ensure_owner, json_dump, json_load, row_dict, timestamp, value


class UploadSessionRepository:
    def __init__(self, database: Database):
        self.database = database

    def create(
        self,
        *,
        owner_id: str,
        upload_id: str,
        analysis_id: str,
        state: UploadSessionState | str,
        strategy: UploadStrategy | str,
        part_size: int,
        part_count: int,
        expires_at: datetime | str,
        object_key: str,
        s3_upload_id: str | None = None,
        expected_source_sha256: str | None = None,
        idempotency_key: str | None = None,
        created_at: datetime | str | None = None,
    ) -> bool:
        now = timestamp(created_at)
        with self.database.transaction() as connection:
            ensure_owner(connection, owner_id, now=now)
            cursor = connection.execute(
                """INSERT OR IGNORE INTO upload_sessions
                   (upload_id, owner_id, analysis_id, state, strategy, part_size, part_count,
                    expires_at, object_key, s3_upload_id, expected_source_sha256,
                    idempotency_key, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (upload_id, owner_id, analysis_id, value(state), value(strategy), part_size, part_count,
                 timestamp(expires_at), object_key, s3_upload_id, expected_source_sha256,
                 idempotency_key, now, now),
            )
            return cursor.rowcount == 1

    def get(self, *, owner_id: str, upload_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM upload_sessions WHERE owner_id = ? AND upload_id = ?",
                (owner_id, upload_id),
            ).fetchone()
            if row is None:
                return None
            record = dict(row)
            parts = connection.execute(
                "SELECT part_number, size_bytes, etag, checksum_sha256 FROM upload_parts "
                "WHERE upload_id = ? ORDER BY part_number", (upload_id,),
            ).fetchall()
        record["result"] = json_load(record.pop("result_json"))
        record["parts"] = [dict(part) for part in parts]
        return record

    def get_by_idempotency_key(self, *, owner_id: str, idempotency_key: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT upload_id FROM upload_sessions WHERE owner_id=? AND idempotency_key=?",
                (owner_id, idempotency_key),
            ).fetchone()
        return self.get(owner_id=owner_id, upload_id=row["upload_id"]) if row else None

    def count_active(self, *, owner_id: str) -> int:
        active = ("created", "uploading", "completing")
        placeholders = ",".join("?" for _ in active)
        with self.database.connect() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM upload_sessions WHERE owner_id=? AND state IN ({placeholders})",
                (owner_id, *active),
            ).fetchone()
        return int(row["count"])

    def transition(
        self,
        *,
        owner_id: str,
        upload_id: str,
        expected_state: UploadSessionState | str,
        new_state: UploadSessionState | str,
        s3_upload_id: str | None = None,
        expected_source_sha256: str | None = None,
        result: Any = None,
        updated_at: datetime | str | None = None,
    ) -> bool:
        assignments = ["state = ?", "updated_at = ?"]
        parameters: list[Any] = [value(new_state), timestamp(updated_at)]
        if s3_upload_id is not None:
            assignments.append("s3_upload_id = ?")
            parameters.append(s3_upload_id)
        if expected_source_sha256 is not None:
            assignments.append("expected_source_sha256 = ?")
            parameters.append(expected_source_sha256)
        if result is not None:
            assignments.append("result_json = ?")
            parameters.append(json_dump(result))
        parameters.extend([owner_id, upload_id, value(expected_state)])
        with self.database.transaction() as connection:
            cursor = connection.execute(
                f"UPDATE upload_sessions SET {', '.join(assignments)} "
                "WHERE owner_id = ? AND upload_id = ? AND state = ?",
                parameters,
            )
            return cursor.rowcount == 1

    def record_part(
        self, *, owner_id: str, upload_id: str, part_number: int,
        size_bytes: int, etag: str, checksum_sha256: str | None = None,
    ) -> bool:
        with self.database.transaction() as connection:
            session = connection.execute(
                "SELECT state FROM upload_sessions WHERE owner_id = ? AND upload_id = ?",
                (owner_id, upload_id),
            ).fetchone()
            if session is None or session["state"] not in {"created", "uploading"}:
                return False
            connection.execute(
                "INSERT INTO upload_parts(upload_id, part_number, size_bytes, etag, checksum_sha256) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(upload_id, part_number) DO UPDATE SET "
                "size_bytes=excluded.size_bytes, etag=excluded.etag, checksum_sha256=excluded.checksum_sha256",
                (upload_id, part_number, size_bytes, etag, checksum_sha256),
            )
            connection.execute(
                "UPDATE upload_sessions SET state='uploading', updated_at=? WHERE owner_id=? AND upload_id=?",
                (timestamp(), owner_id, upload_id),
            )
            return True

    def commit_uploaded(
        self,
        *,
        owner_id: str,
        upload_id: str,
        job_id: str,
        expected_source_sha256: str | None,
        result: dict[str, Any],
        actor_id: str,
        now: datetime | str | None = None,
    ) -> bool:
        """Atomically mark upload complete, queue validation, and audit it.

        The caller first verifies S3 state. This transaction is the durable
        commit point; a retry after a crash sees the already-uploaded state and
        cannot create a second validation job.
        """

        when = timestamp(now)
        with self.database.transaction() as connection:
            session = connection.execute(
                "SELECT analysis_id, state FROM upload_sessions WHERE owner_id=? AND upload_id=?",
                (owner_id, upload_id),
            ).fetchone()
            if session is None or session["state"] != UploadSessionState.COMPLETING.value:
                return False
            analysis_id = session["analysis_id"]
            analysis = connection.execute(
                "SELECT status FROM analyses WHERE owner_id=? AND analysis_id=?",
                (owner_id, analysis_id),
            ).fetchone()
            if analysis is None or analysis["status"] != "awaiting_upload":
                return False

            session_update = connection.execute(
                """UPDATE upload_sessions SET state='uploaded', result_json=?, updated_at=?,
                   expected_source_sha256=COALESCE(?, expected_source_sha256)
                   WHERE owner_id=? AND upload_id=? AND state='completing'""",
                (json_dump(result), when, expected_source_sha256, owner_id, upload_id),
            )
            analysis_update = connection.execute(
                """UPDATE analyses SET status='validating', stage='download', progress=0,
                   updated_at=? WHERE owner_id=? AND analysis_id=? AND status='awaiting_upload'""",
                (when, owner_id, analysis_id),
            )
            if session_update.rowcount != 1 or analysis_update.rowcount != 1:
                raise RuntimeError("upload or analysis state changed during completion commit")

            connection.execute(
                """INSERT INTO jobs
                   (job_id, owner_id, analysis_id, job_type, status, payload_json, attempts,
                    max_attempts, available_at, created_at, updated_at)
                   VALUES (?, ?, ?, 'validate_upload', 'queued', ?, 0, 3, ?, ?, ?)""",
                (job_id, owner_id, analysis_id, json_dump({"upload_id": upload_id}), when, when, when),
            )
            connection.execute(
                """INSERT INTO audit_records
                   (owner_id, event_type, actor_id, target_type, target_id, details_json, occurred_at)
                   VALUES (?, 'upload.completed', ?, 'upload', ?, ?, ?)""",
                (owner_id, actor_id, upload_id, json_dump({"analysis_id": analysis_id, "job_id": job_id}), when),
            )
            return True
