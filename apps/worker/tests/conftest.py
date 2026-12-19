"""Worker integration fixtures using generated media, SQLite, and in-memory object storage."""

from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from crowdguard_platform.db import Database
from crowdguard_platform.repositories import (
    AnalysisRepository,
    ArtifactRepository,
    AuditRepository,
    JobRepository,
    UploadSessionRepository,
    ZoneConfigRepository,
)
from crowdguard_platform.storage.s3 import S3ObjectStore


class MemoryObjectStore:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}
        self.deleted_prefixes: list[str] = []
        self.deleted_objects: list[str] = []

    def get_to_file(self, key, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.objects[key])

    def put_file(self, key, path, *, content_type):
        self.objects[key] = Path(path).read_bytes()
        self.content_types[key] = content_type

    def delete_object(self, key):
        self.deleted_objects.append(key)
        self.objects.pop(key, None)

    def delete_prefix(self, prefix):
        self.deleted_prefixes.append(prefix)
        for key in list(self.objects):
            if key.startswith(prefix):
                del self.objects[key]

    def head(self, key):
        content = self.objects[key]
        return {"content_length": len(content), "checksum_sha256": hashlib.sha256(content).hexdigest()}


@pytest.fixture
def worker_context(tmp_path):
    database = Database(tmp_path / "worker.sqlite3")
    database.initialize()
    return {
        "database": database,
        "analyses": AnalysisRepository(database),
        "uploads": UploadSessionRepository(database),
        "jobs": JobRepository(database),
        "artifacts": ArtifactRepository(database),
        "audit": AuditRepository(database),
        "zones": ZoneConfigRepository(database),
        "object_store": MemoryObjectStore(),
        "temp_root": tmp_path / "worker-temp",
    }


def seed_uploaded_analysis(context, *, owner_id="owner-a", analysis_id="analysis-a", upload_id="upload-a", source_bytes=b""):
    now = datetime.now(timezone.utc)
    context["analyses"].create(
        owner_id=owner_id,
        analysis_id=analysis_id,
        status="validating",
        source={"display_name": "event.mp4", "size_bytes": len(source_bytes), "content_type": "video/mp4"},
        created_at=now,
    )
    context["uploads"].create(
        owner_id=owner_id,
        upload_id=upload_id,
        analysis_id=analysis_id,
        state="uploaded",
        strategy="single",
        part_size=max(1, len(source_bytes)),
        part_count=1,
        expires_at=now + timedelta(hours=1),
        object_key=f"uploads/{analysis_id}/source",
        expected_source_sha256=base64.b64encode(hashlib.sha256(source_bytes).digest()).decode("ascii"),
        created_at=now,
    )
    context["object_store"].objects[f"uploads/{analysis_id}/source"] = source_bytes


@pytest.fixture
def seed_upload():
    return seed_uploaded_analysis


@pytest.fixture
def real_s3_store():
    """Expose the real adapter type for contract/type tests without starting AWS."""

    return S3ObjectStore
