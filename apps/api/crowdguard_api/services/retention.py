"""Explicit, injectable retention sweep for terminal analyses."""

from __future__ import annotations

from datetime import datetime, timezone

from .analyses import AnalysisServiceError
from crowdguard_contracts.errors import ErrorCode


class RetentionService:
    def __init__(self, *, analyses, object_store):
        self.analyses = analyses
        self.object_store = object_store

    def run(self, *, cutoff: datetime, limit: int = 100) -> list[str]:
        candidates = self.analyses.list_expired(cutoff=cutoff, limit=limit)
        deleted = []
        for item in candidates:
            analysis_id = item["analysis_id"]
            owner_id = item["owner_id"]
            try:
                self.object_store.delete_prefix(f"uploads/{analysis_id}/")
                self.object_store.delete_prefix(f"analyses/{analysis_id}/")
            except Exception as exc:
                raise AnalysisServiceError(
                    ErrorCode.PROCESSING_FAILED,
                    "Expired analysis data could not be deleted",
                    status_code=503,
                ) from exc
            if self.analyses.delete_with_audit(
                owner_id=owner_id,
                analysis_id=analysis_id,
                actor_id="retention-service",
                now=datetime.now(timezone.utc),
            ):
                deleted.append(analysis_id)
        return deleted
