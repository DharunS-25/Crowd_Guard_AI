"""Runtime settings for the platform persistence layer."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_path: Path = Path("var/crowdguard.db")
    sqlite_busy_timeout_ms: int = 5_000

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_path=Path(os.getenv("CROWDGUARD_DATABASE_PATH", "var/crowdguard.db")),
            sqlite_busy_timeout_ms=int(os.getenv("CROWDGUARD_SQLITE_BUSY_TIMEOUT_MS", "5000")),
        )

    def __post_init__(self) -> None:
        if self.sqlite_busy_timeout_ms < 0:
            raise ValueError("sqlite_busy_timeout_ms must be non-negative")
