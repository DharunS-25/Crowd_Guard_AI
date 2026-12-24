"""Periodic upload expiry logic with an injected owner-scoped candidate source.

The deployment scheduler supplies expired session IDs from its repository
query. This module owns S3 cleanup and state transitions without reaching
through the platform boundary into SQLite.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping, Protocol

from .uploads import UploadService


class ExpiredUploadCandidateSource(Protocol):
    def list_expired_uploads(
        self, *, now: datetime, limit: int
    ) -> Iterable[Mapping[str, str]]: ...


@dataclass(frozen=True)
class SweepResult:
    examined: int
    expired: int
    failed: int


def sweep_expired_uploads(
    *,
    service: UploadService,
    candidates: ExpiredUploadCandidateSource,
    now: datetime | None = None,
    limit: int = 100,
) -> SweepResult:
    """Expire a bounded batch; failures do not prevent processing later rows."""

    if limit < 1:
        raise ValueError("limit must be positive")
    cutoff = now or datetime.now(timezone.utc)
    examined = expired = failed = 0
    for candidate in candidates.list_expired_uploads(now=cutoff, limit=limit):
        if examined >= limit:
            break
        examined += 1
        try:
            if service.expire(owner_id=candidate["owner_id"], upload_id=candidate["upload_id"]):
                expired += 1
        except Exception:
            # The next scheduler pass retries; avoid logging URLs or provider
            # exception payloads that may include request details.
            failed += 1
    return SweepResult(examined=examined, expired=expired, failed=failed)
