# CrowdGuard S3 deployment templates

These files are parameterized policy/configuration templates. They are not ready to apply until every placeholder is replaced and the open retention, encryption, and audit decisions below are approved. Keep generated deployment copies outside the repository; never commit real bucket names, account IDs, or credentials.

## Required values and open decisions

Replace these tokens in deployment copies:

- `__BUCKET_NAME__`: the private S3 bucket name used by the API and worker.
- `__APP_ORIGIN__`: the exact browser origin, including scheme and port where applicable, with no path. For local development this could be `http://127.0.0.1:4173`; production must use the deployed HTTPS origin. Do not use `*`.
- `__ACCOUNT_ID__`: the AWS account ID when constructing role ARNs and runtime trust policies. Keep role trust policies separate from these permission policies and restrict trust to the selected API and worker compute identities.
- `__UPLOADS_RETENTION_DAYS__` and `__ANALYSES_RETENTION_DAYS__`: replace each quoted token with an approved positive integer in a deployment copy. The lifecycle template is intentionally not accepted by AWS while these tokens remain.

Do not deploy until the owners resolve these recorded decisions:

- **D-11 — retention:** product/privacy must approve source-video, artifact, database, and audit retention periods. Use those approved values for the two S3 lifecycle expiration rules; database and audit cleanup require their own controls.
- **D-13 — encryption:** choose SSE-S3 or SSE-KMS. Configure default bucket encryption before uploads. If using SSE-KMS, update the KMS key policy for both the API signer and worker roles and configure the upload API's encryption headers consistently.
- **D-14 — audit logging:** choose CloudTrail S3 data events or S3 server access logging, a separate destination bucket, and the approved log retention. These templates do not create that destination or logging configuration.

The identity policies are deliberately separate. The API signer can create/manage `uploads/*`, read source and result objects for verification/download signing, and delete objects for rejection/retention. The worker can read `uploads/*` and write/delete `analyses/*`; it has no signing or bucket-list permissions. Attach each policy to a separate role and use a trust policy scoped to the actual runtime identity.

## Apply after approval

1. Copy the JSON files to a deployment-only directory and replace all placeholders. In `lifecycle.json`, convert both retention values from quoted tokens to JSON integers.
2. Create the bucket in the approved region, then enable all four S3 Block Public Access controls at both the bucket and account level. For the bucket, the AWS CLI setting is:

   ```powershell
   aws s3api put-public-access-block --bucket $Bucket --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
   ```

3. Apply the prepared bucket policy, CORS, and lifecycle configuration:

   ```powershell
   aws s3api put-bucket-policy --bucket $Bucket --policy file://bucket-policy.deploy.json
   aws s3api put-bucket-cors --bucket $Bucket --cors-configuration file://cors.deploy.json
   aws s3api put-bucket-lifecycle-configuration --bucket $Bucket --lifecycle-configuration file://lifecycle.deploy.json
   ```

4. Create separate API signer and worker IAM roles. Attach `iam-api-signer.json` only to the API signer role and `iam-worker.json` only to the worker role. Configure each trust policy for the chosen compute service and runtime identity; use `__ACCOUNT_ID__` when forming account-scoped role ARNs.
5. Confirm the bucket policy denies non-TLS requests, public access blocks are enabled, the selected default encryption is active, CORS contains only the exact app origin, and lifecycle values match the approved retention decision. Check the effective IAM permissions for both roles before enabling uploads.

## Local verification

The static checks live in `tests/core/test_infra_templates.py`. The UP-15 check runs against a local S3-compatible server when these variables are set; use only a disposable local test bucket:

```powershell
$env:CROWDGUARD_S3_TEST_ENDPOINT_URL = "http://127.0.0.1:5000"
$env:CROWDGUARD_S3_TEST_BUCKET = "crowdguard-local"
$env:CROWDGUARD_S3_TEST_ALLOWED_ORIGIN = "http://127.0.0.1:4173"
.\.venv\Scripts\python.exe -m pytest tests/core/test_infra_templates.py -q
```

UP-15 sends a browser-style `PUT` preflight with `content-type` and `x-amz-checksum-sha256`, verifies the configured origin receives `ETag`, and verifies another origin receives no CORS permission. The test creates and aborts a temporary multipart upload. It does not prove AWS behavior; Moto parity gaps are recorded in `docs/architecture/s3-upload.md` §2.1.

## Human-run AWS sandbox checklist

This checklist remains unrun until an operator has an approved disposable AWS bucket and permission to configure it. Do not use production footage or production IAM roles.

- [ ] Replace placeholders with sandbox-only values and apply the approved CORS, TLS policy, encryption, lifecycle, and role policies.
- [ ] Verify the API role can create an upload and presign `UploadPart` only under `uploads/*`; verify the worker role cannot sign URLs or access `analyses/*` outside its write/delete scope.
- [ ] Upload multiple parts from the exact allowed app origin; verify the `x-amz-checksum-sha256` header is signed and S3 accepts correct checksums.
- [ ] Confirm the browser can read `ETag`; confirm preflight from a different origin is denied.
- [ ] Verify an expired part URL is rejected, a bad checksum fails, `ListParts` pagination resumes correctly, repeated completion reconciles safely, and abort does not leave an incomplete multipart upload.
- [ ] Confirm non-TLS requests are denied, public access remains blocked, lifecycle rules match D-11, and the D-14 audit destination receives events.
- [ ] Record the AWS region, template revision, date, and pass/fail results here without recording credentials or sensitive video identifiers.

**Current AWS sandbox result:** Not run. No approved sandbox bucket or AWS test authorization was available for this task. The local Moto check is not an AWS parity substitute.
