"""Deterministic fixtures for the upload API tests."""

from datetime import datetime, timezone

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from fastapi import Header, HTTPException

from crowdguard_api.auth import get_owner_id
from crowdguard_api.main import UploadConfig, create_app
from crowdguard_platform.db import Database


class FakeObjectStore:
    def __init__(self):
        self.created = []
        self.parts = {}
        self.objects = {}
        self.aborted = []
        self.completed = []
        self.completed_upload_ids = set()
        self._next = 0

    def create_multipart_upload(self, key, *, content_type, checksum_algorithm="SHA256"):
        self._next += 1
        upload_id = f"private-s3-upload-{self._next}"
        self.created.append((key, content_type, upload_id))
        self.parts[(key, upload_id)] = []
        return upload_id

    def presign_upload_part(self, key, upload_id, *, part_number, checksum_sha256, expires_in):
        return {
            "url": f"https://s3.example.test/{key}?part={part_number}&opaque=do-not-log",
            "required_headers": {"x-amz-checksum-sha256": checksum_sha256},
        }

    def presign_put(self, key, *, content_type, checksum_sha256, expires_in):
        return {
            "url": f"https://s3.example.test/{key}?opaque=do-not-log",
            "required_headers": {
                "content-type": content_type,
                "x-amz-checksum-sha256": checksum_sha256,
            },
        }

    def list_parts(self, key, upload_id, *, page_size=None):
        if upload_id in self.completed_upload_ids:
            raise ClientError(
                {"Error": {"Code": "NoSuchUpload", "Message": "already completed"}},
                "ListParts",
            )
        return list(self.parts.get((key, upload_id), []))

    def complete_multipart_upload(self, key, upload_id, parts):
        self.completed.append((key, upload_id, list(parts)))
        self.objects[key] = {
            "content_length": sum(part["size_bytes"] for part in self.parts[(key, upload_id)]),
            "checksum_sha256": "composite-checksum",
            "checksum_type": "COMPOSITE",
        }
        self.completed_upload_ids.add(upload_id)
        self.parts.pop((key, upload_id), None)
        return {"etag": '"completed"'}

    def head(self, key):
        return dict(self.objects[key])

    def abort_multipart_upload(self, key, upload_id):
        self.aborted.append((key, upload_id))
        self.parts.pop((key, upload_id), None)

    def delete_object(self, key):
        self.objects.pop(key, None)


@pytest.fixture
def api_environment(tmp_path):
    database = Database(tmp_path / "api.sqlite3")
    database.initialize()
    object_store = FakeObjectStore()
    config = UploadConfig(
        max_bytes=32 * 1024 * 1024,
        multipart_threshold_bytes=8 * 1024 * 1024,
        part_size_bytes=8 * 1024 * 1024,
        max_active_uploads=3,
        max_active_analyses=5,
        max_create_per_minute=20,
    )
    app = create_app(database=database, object_store=object_store, upload_config=config)

    def test_owner_id(x_owner_id: str | None = Header(default=None, alias="X-Owner-ID")) -> str:
        if not x_owner_id:
            raise HTTPException(status_code=401, detail="An owner principal is required")
        return x_owner_id

    app.dependency_overrides[get_owner_id] = test_owner_id
    with TestClient(app) as client:
        yield client, database, object_store, config


def upload_body(*, size=1024, display_name="event.mp4", content_type="video/mp4"):
    return {
        "display_name": display_name,
        "size_bytes": size,
        "content_type": content_type,
        "authorization_attested": True,
    }


def sha256_b64(fill="A"):
    return fill * 43 + "="
