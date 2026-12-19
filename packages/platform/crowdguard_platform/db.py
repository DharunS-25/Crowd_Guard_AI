"""SQLite connection management and ordered SQL migrations."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .settings import Settings


class Database:
    def __init__(self, path: str | Path | Settings, *, busy_timeout_ms: int = 5_000):
        if isinstance(path, Settings):
            self.path = path.database_path
            self.busy_timeout_ms = path.sqlite_busy_timeout_ms
        else:
            self.path = Path(path)
            self.busy_timeout_ms = busy_timeout_ms
        if self.busy_timeout_ms < 0:
            raise ValueError("busy_timeout_ms must be non-negative")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            str(self.path),
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self, *, immediate: bool = True) -> Iterator[sqlite3.Connection]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            try:
                yield connection
            except Exception:
                connection.rollback()
                raise
            else:
                connection.commit()

    def initialize(self) -> None:
        """Apply every packaged migration once and enable WAL for file databases."""

        with self.connect() as connection:
            if str(self.path) != ":memory:":
                connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            migration_dir = Path(__file__).parent / "migrations"
            for migration in sorted(migration_dir.glob("*.sql")):
                exists = connection.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = ?", (migration.name,)
                ).fetchone()
                if exists:
                    continue
                # executescript commits implicitly, so keep the version insert in
                # the script to ensure it is recorded only after the DDL succeeds.
                script = migration.read_text(encoding="utf-8")
                connection.executescript(script)
                connection.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version, applied_at) "
                    "VALUES (?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                    (migration.name,),
                )
