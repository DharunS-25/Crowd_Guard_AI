"""Amazon S3 object store with signed checksum headers and paged listings."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from .object_store import ObjectStoreError


class S3ObjectStore:
    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str | None = None,
        region_name: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        session_token: str | None = None,
        addressing_style: str = "auto",
        client=None,
    ):
        if not bucket:
            raise ValueError("bucket is required")
        self.bucket = bucket
        self.client = client or boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region_name,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            aws_session_token=session_token,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": addressing_style},
            ),
        )

    def create_multipart_upload(self, key: str, *, content_type: str, checksum_algorithm: str = "SHA256") -> str:
        parameters: dict[str, Any] = {"Bucket": self.bucket, "Key": key, "ContentType": content_type}
        if checksum_algorithm:
            parameters["ChecksumAlgorithm"] = checksum_algorithm
            if checksum_algorithm == "SHA256":
                parameters["ChecksumType"] = "COMPOSITE"
        response = self.client.create_multipart_upload(**parameters)
        return response["UploadId"]

    def presign_upload_part(
        self, key: str, upload_id: str, *, part_number: int, checksum_sha256: str, expires_in: int
    ) -> dict[str, Any]:
        url = self.client.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "UploadId": upload_id,
                "PartNumber": part_number,
                "ChecksumSHA256": checksum_sha256,
            },
            ExpiresIn=expires_in,
            HttpMethod="PUT",
        )
        return {"url": url, "required_headers": {"x-amz-checksum-sha256": checksum_sha256}}

    def presign_put(
        self, key: str, *, content_type: str, checksum_sha256: str, expires_in: int
    ) -> dict[str, Any]:
        url = self.client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ContentType": content_type,
                "ChecksumSHA256": checksum_sha256,
            },
            ExpiresIn=expires_in,
            HttpMethod="PUT",
        )
        return {
            "url": url,
            "required_headers": {
                "content-type": content_type,
                "x-amz-checksum-sha256": checksum_sha256,
            },
        }

    def list_parts(
        self, key: str, upload_id: str, *, page_size: int | None = None
    ) -> list[dict[str, Any]]:
        marker = 0
        parts: list[dict[str, Any]] = []
        while True:
            parameters: dict[str, Any] = {
                "Bucket": self.bucket,
                "Key": key,
                "UploadId": upload_id,
                "PartNumberMarker": marker,
            }
            if page_size is not None:
                parameters["MaxParts"] = page_size
            response = self.client.list_parts(**parameters)
            for item in response.get("Parts", []):
                parts.append(
                    {
                        "part_number": item["PartNumber"],
                        "size_bytes": item["Size"],
                        "etag": item["ETag"],
                        "checksum_sha256": item.get("ChecksumSHA256"),
                    }
                )
            if not response.get("IsTruncated"):
                return parts
            next_marker = response.get("NextPartNumberMarker")
            if next_marker is None or next_marker <= marker:
                raise ObjectStoreError("S3 returned a non-progressing multipart part marker")
            marker = next_marker

    def complete_multipart_upload(
        self, key: str, upload_id: str, parts: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        ordered = sorted(parts, key=lambda part: int(part.get("part_number", part.get("PartNumber"))))
        aws_parts = []
        for part in ordered:
            item = {
                "PartNumber": int(part.get("part_number", part.get("PartNumber"))),
                "ETag": str(part.get("etag", part.get("ETag"))),
            }
            checksum = part.get("checksum_sha256", part.get("ChecksumSHA256"))
            if checksum is not None:
                item["ChecksumSHA256"] = checksum
            aws_parts.append(item)
        response = self.client.complete_multipart_upload(
            Bucket=self.bucket,
            Key=key,
            UploadId=upload_id,
            MultipartUpload={"Parts": aws_parts},
        )
        return {
            "etag": response.get("ETag"),
            "checksum_sha256": response.get("ChecksumSHA256"),
            "checksum_type": response.get("ChecksumType"),
        }

    def abort_multipart_upload(self, key: str, upload_id: str) -> None:
        for _ in range(3):
            try:
                self.client.abort_multipart_upload(Bucket=self.bucket, Key=key, UploadId=upload_id)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in {"NoSuchUpload", "404"}:
                    return
                raise
            try:
                parts = self.list_parts(key, upload_id)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in {"NoSuchUpload", "404"}:
                    return
                raise
            if not parts:
                return
        raise ObjectStoreError("multipart upload still has parts after abort retries")

    def head(self, key: str) -> dict[str, Any]:
        response = self.client.head_object(Bucket=self.bucket, Key=key, ChecksumMode="ENABLED")
        return {
            "content_length": response["ContentLength"],
            "content_type": response.get("ContentType"),
            "etag": response.get("ETag"),
            "checksum_sha256": response.get("ChecksumSHA256"),
            "checksum_type": response.get("ChecksumType"),
            "metadata": response.get("Metadata", {}),
        }

    def presign_get(self, key: str, *, expires_in: int, filename: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"Bucket": self.bucket, "Key": key}
        if filename:
            safe_filename = filename.replace("\r", "").replace("\n", "")
            params["ResponseContentDisposition"] = f'attachment; filename="{quote(safe_filename)}"'
        url = self.client.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=expires_in, HttpMethod="GET"
        )
        return {"url": url}

    def get_to_file(self, key: str, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        try:
            with path.open("wb") as output:
                for chunk in response["Body"].iter_chunks(chunk_size=1024 * 1024):
                    if chunk:
                        output.write(chunk)
        finally:
            response["Body"].close()

    def put_file(self, key: str, path: Path, *, content_type: str) -> None:
        self.client.upload_file(
            str(path),
            self.bucket,
            key,
            ExtraArgs={"ContentType": content_type},
        )

    def delete_object(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def delete_prefix(self, prefix: str) -> None:
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            objects = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if objects:
                self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": objects, "Quiet": True})
