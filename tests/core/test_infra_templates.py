"""Static S3 guardrails and opt-in CORS integration coverage."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest


S3_DIR = Path(__file__).resolve().parents[2] / "infra" / "s3"


def _json_template(name: str) -> dict:
    return json.loads((S3_DIR / name).read_text(encoding="utf-8"))


def test_cl04_templates_keep_the_required_bucket_guardrails() -> None:
    bucket_policy = _json_template("bucket-policy.json")
    cors = _json_template("cors.json")
    lifecycle = _json_template("lifecycle.json")
    readme = (S3_DIR / "README.md").read_text(encoding="utf-8")

    statements = bucket_policy["Statement"]
    assert any(
        statement.get("Effect") == "Deny"
        and statement.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport") in (False, "false")
        for statement in statements
    )
    assert any(
        "AbortIncompleteMultipartUpload" in rule
        and rule["AbortIncompleteMultipartUpload"].get("DaysAfterInitiation") == 1
        for rule in lifecycle["Rules"]
    )
    assert all(origin != "*" for rule in cors["CORSRules"] for origin in rule["AllowedOrigins"])
    assert "__APP_ORIGIN__" in cors["CORSRules"][0]["AllowedOrigins"]
    assert {"PUT", "GET", "HEAD"} <= set(cors["CORSRules"][0]["AllowedMethods"])
    assert {"content-type", "x-amz-checksum-sha256"} <= set(cors["CORSRules"][0]["AllowedHeaders"])
    assert "ETag" in cors["CORSRules"][0]["ExposeHeaders"]
    assert "BlockPublicAcls=true" in readme
    assert "IgnorePublicAcls=true" in readme
    assert "BlockPublicPolicy=true" in readme
    assert "RestrictPublicBuckets=true" in readme


def test_iam_policies_grant_only_the_documented_prefix_actions() -> None:
    api_policy = _json_template("iam-api-signer.json")
    worker_policy = _json_template("iam-worker.json")

    def action_resources(policy: dict) -> set[tuple[str, str]]:
        return {
            (action, resource)
            for statement in policy["Statement"]
            for action in ([statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])
            for resource in ([statement["Resource"]] if isinstance(statement["Resource"], str) else statement["Resource"])
        }

    bucket = "arn:aws:s3:::__BUCKET_NAME__"
    assert action_resources(api_policy) == {
        ("s3:PutObject", f"{bucket}/uploads/*"),
        ("s3:AbortMultipartUpload", f"{bucket}/uploads/*"),
        ("s3:ListMultipartUploadParts", f"{bucket}/uploads/*"),
        ("s3:GetObject", f"{bucket}/uploads/*"),
        ("s3:GetObject", f"{bucket}/analyses/*"),
        ("s3:DeleteObject", f"{bucket}/uploads/*"),
        ("s3:DeleteObject", f"{bucket}/analyses/*"),
    }
    assert action_resources(worker_policy) == {
        ("s3:GetObject", f"{bucket}/uploads/*"),
        ("s3:PutObject", f"{bucket}/analyses/*"),
        ("s3:DeleteObject", f"{bucket}/analyses/*"),
    }
    serialized = json.dumps([api_policy, worker_policy])
    assert "s3:*" not in serialized
    assert "__BUCKET_NAME__" in serialized


def test_lifecycle_retention_values_are_explicit_unresolved_placeholders() -> None:
    lifecycle = _json_template("lifecycle.json")
    by_prefix = {rule.get("Filter", {}).get("Prefix"): rule for rule in lifecycle["Rules"]}
    assert by_prefix["uploads/"]["Expiration"]["Days"] == "__UPLOADS_RETENTION_DAYS__"
    assert by_prefix["analyses/"]["Expiration"]["Days"] == "__ANALYSES_RETENTION_DAYS__"


def test_readme_keeps_account_and_open_security_decisions_as_deployment_inputs() -> None:
    readme = (S3_DIR / "README.md").read_text(encoding="utf-8")
    assert "__ACCOUNT_ID__" in readme
    assert "__APP_ORIGIN__" in readme
    for decision in ("D-11", "D-13", "D-14"):
        assert decision in readme


def test_up15_local_cors_preflight_accepts_only_the_configured_origin() -> None:
    endpoint = os.getenv("CROWDGUARD_S3_TEST_ENDPOINT_URL")
    bucket = os.getenv("CROWDGUARD_S3_TEST_BUCKET")
    allowed_origin = os.getenv("CROWDGUARD_S3_TEST_ALLOWED_ORIGIN")
    if not endpoint or not bucket or not allowed_origin:
        pytest.skip("Set CROWDGUARD_S3_TEST_ENDPOINT_URL, CROWDGUARD_S3_TEST_BUCKET, and CROWDGUARD_S3_TEST_ALLOWED_ORIGIN to run UP-15.")

    import boto3

    region = os.getenv("AWS_REGION", "us-east-1")
    s3 = boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=region,
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
    )
    cors = _json_template("cors.json")["CORSRules"][0]
    cors["AllowedOrigins"] = [allowed_origin]
    s3.put_bucket_cors(Bucket=bucket, CORSConfiguration={"CORSRules": [cors]})

    key = "uploads/infra-cors-probe/source"
    upload_id = s3.create_multipart_upload(Bucket=bucket, Key=key)["UploadId"]

    def preflight(origin: str):
        request = Request(
            signed_url,
            method="OPTIONS",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "content-type,x-amz-checksum-sha256",
            },
        )
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, response.headers
        except HTTPError as response:
            return response.code, response.headers

    try:
        checksum = base64.b64encode(hashlib.sha256(b"probe").digest()).decode("ascii")
        signed_url = s3.generate_presigned_url(
            "upload_part",
            Params={"Bucket": bucket, "Key": key, "UploadId": upload_id, "PartNumber": 1, "ChecksumSHA256": checksum},
            ExpiresIn=300,
        )
        allowed_status, allowed_headers = preflight(allowed_origin)
        assert 200 <= allowed_status < 300
        assert allowed_headers.get("Access-Control-Allow-Origin") == allowed_origin
        assert "x-amz-checksum-sha256" in allowed_headers.get("Access-Control-Allow-Headers", "").lower()
        assert "etag" in allowed_headers.get("Access-Control-Expose-Headers", "").lower()

        denied_status, denied_headers = preflight("https://not-the-app.example")
        assert denied_status >= 400 or denied_headers.get("Access-Control-Allow-Origin") != "https://not-the-app.example"
    finally:
        s3.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=upload_id)
