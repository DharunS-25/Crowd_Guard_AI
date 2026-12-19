"""Owner-scoped artifact metadata for completed analysis runs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Iterable, Mapping

from ..db import Database
from ._common import ensure_owner, row_dict, timestamp


class ArtifactRepository:
    def __init__(self, database: Database):
        self.database = database

    def register(
        self,
        *,
        owner_id: str,
        analysis_id: str,
        run_id: str,
        name: str,
        object_key: str,
        sha256: str,
        size_bytes: int,
        content_type: str,
        artifact_id: str | None = None,
        created_at: datetime | str | None = None,
    ) -> bool:
        identifier = artifact_id or f"art_{uuid.uuid4().hex}"
        now = timestamp(created_at)
        with self.database.transaction() as connection:
            ensure_owner(connection, owner_id, now=now)
            connection.execute(
                "INSERT OR IGNORE INTO runs(owner_id, analysis_id, run_id, status, created_at) "
                "VALUES (?, ?, ?, 'registering', ?)",
                (owner_id, analysis_id, run_id, now),
            )
            cursor = connection.execute(
                """INSERT OR IGNORE INTO artifacts
                   (artifact_id, owner_id, analysis_id, run_id, name, object_key, sha256,
                    size_bytes, content_type, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (identifier, owner_id, analysis_id, run_id, name, object_key, sha256,
                 size_bytes, content_type, now),
            )
            return cursor.rowcount == 1

    def list_for_analysis(self, *, owner_id: str, analysis_id: str, run_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM artifacts WHERE owner_id=? AND analysis_id=?"
        parameters: list[Any] = [owner_id, analysis_id]
        if run_id is not None:
            sql += " AND run_id=?"
            parameters.append(run_id)
        sql += " ORDER BY run_id, name"
        with self.database.connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]

    def register_run(
        self,
        *,
        owner_id: str,
        analysis_id: str,
        run_id: str,
        artifacts: Iterable[Mapping[str, Any]],
        expected_analysis_status: str = "processing",
        completed_at: datetime | str | None = None,
    ) -> bool:
        """Atomically publish all run artifacts and link the completed result.

        Readers cannot observe a subset of the artifacts: run completion and
        the analysis result pointer commit in the same SQLite transaction.
        Repeating a successful registration for the active run is idempotent.
        """

        rows = list(artifacts)
        if not rows:
            raise ValueError("a completed run must register at least one artifact")
        now = timestamp(completed_at)
        with self.database.transaction() as connection:
            analysis = connection.execute(
                "SELECT status, result_run_id FROM analyses WHERE owner_id=? AND analysis_id=?",
                (owner_id, analysis_id),
            ).fetchone()
            if analysis is None:
                return False
            existing_run = connection.execute(
                "SELECT status FROM runs WHERE owner_id=? AND analysis_id=? AND run_id=?",
                (owner_id, analysis_id, run_id),
            ).fetchone()
            if (
                analysis["status"] == "completed"
                and analysis["result_run_id"] == run_id
                and existing_run is not None
                and existing_run["status"] == "completed"
            ):
                return True
            if analysis["status"] != expected_analysis_status:
                return False

            connection.execute(
                """INSERT INTO runs(owner_id, analysis_id, run_id, status, created_at)
                   VALUES (?, ?, ?, 'registering', ?)
                   ON CONFLICT(owner_id, analysis_id, run_id) DO UPDATE SET status='registering'""",
                (owner_id, analysis_id, run_id, now),
            )
            for artifact in rows:
                connection.execute(
                    """INSERT INTO artifacts
                       (artifact_id, owner_id, analysis_id, run_id, name, object_key, sha256,
                        size_bytes, content_type, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(owner_id, analysis_id, run_id, name) DO UPDATE SET
                         object_key=excluded.object_key, sha256=excluded.sha256,
                         size_bytes=excluded.size_bytes, content_type=excluded.content_type""",
                    (
                        artifact.get("artifact_id") or f"art_{uuid.uuid4().hex}",
                        owner_id,
                        analysis_id,
                        run_id,
                        artifact["name"],
                        artifact["object_key"],
                        artifact["sha256"],
                        artifact["size_bytes"],
                        artifact["content_type"],
                        now,
                    ),
                )
            connection.execute(
                "UPDATE runs SET status='completed', completed_at=? "
                "WHERE owner_id=? AND analysis_id=? AND run_id=?",
                (now, owner_id, analysis_id, run_id),
            )
            updated = connection.execute(
                """UPDATE analyses SET status='completed', stage='register', progress=1,
                   result_run_id=?, updated_at=?
                   WHERE owner_id=? AND analysis_id=? AND status=?""",
                (run_id, now, owner_id, analysis_id, expected_analysis_status),
            )
            if updated.rowcount != 1:
                raise RuntimeError("analysis state changed during run registration")
            return True
