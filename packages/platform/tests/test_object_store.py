"""S3 object-store adapter integration tests against the local moto server."""

import base64
import hashlib
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.config import Config
from moto.server import ThreadedMotoServer

from crowdguard_platform.storage.s3 import S3ObjectStore


@pytest.fixture
def s3_store():
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    endpoint = f"http://{host}:{port}"
    bucket = "crowdguard-object-store-tests"
    client = boto3.client(
        "s3", endpoint_url=endpoint, region_name="us-east-1",
        aws_access_key_id="test", aws_secret_access_key="test",
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )
    client.create_bucket(Bucket=bucket)
    store = S3ObjectStore(
        bucket=bucket, endpoint_url=endpoint, region_name="us-east-1",
        access_key_id="test", secret_access_key="test",
    )
    try:
        yield store, client
    finally:
        server.stop()


def test_multipart_part_listing_paginates_and_presigned_checksum_is_signed(s3_store):
    store, client = s3_store
    key = "uploads/analysis-a/source"
    upload_id = store.create_multipart_upload(key, content_type="video/mp4")
    data1 = b"x" * (5 * 1024 * 1024)
    data2 = b"tail"
    checksum = lambda data: base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
    for number, data in ((1, data1), (2, data2)):
        client.upload_part(Bucket=store.bucket, Key=key, UploadId=upload_id, PartNumber=number, Body=data)

    parts = store.list_parts(key, upload_id, page_size=1)
    assert [part["part_number"] for part in parts] == [1, 2]
    assert [part["size_bytes"] for part in parts] == [len(data1), len(data2)]

    signed = store.presign_upload_part(
        key, upload_id, part_number=3, checksum_sha256=checksum(data2), expires_in=60
    )
    query = parse_qs(urlparse(signed["url"]).query)
    assert "x-amz-checksum-sha256" in query.get("X-Amz-SignedHeaders", [""])[0]
    assert signed["required_headers"] == {"x-amz-checksum-sha256": checksum(data2)}


def test_single_object_file_round_trip_head_and_prefix_delete(tmp_path, s3_store):
    store, _ = s3_store
    local_source = tmp_path / "source.mp4"
    local_source.write_bytes(b"video bytes")
    store.put_file("uploads/analysis-b/source", local_source, content_type="video/mp4")

    metadata = store.head("uploads/analysis-b/source")
    assert metadata["content_length"] == len(b"video bytes")
    assert metadata["content_type"] == "video/mp4"
    assert "url" in store.presign_get("uploads/analysis-b/source", expires_in=60)

    downloaded = tmp_path / "downloaded.mp4"
    store.get_to_file("uploads/analysis-b/source", downloaded)
    assert downloaded.read_bytes() == b"video bytes"
    store.delete_prefix("uploads/analysis-b/")
    with pytest.raises(ClientError):
        store.head("uploads/analysis-b/source")


def test_abort_multipart_upload_is_idempotent(s3_store):
    store, _ = s3_store
    key = "uploads/analysis-c/source"
    upload_id = store.create_multipart_upload(key, content_type="video/mp4")
    store.abort_multipart_upload(key, upload_id)
    store.abort_multipart_upload(key, upload_id)
