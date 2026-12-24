# S3 direct-upload design

**Status:** [Proposed] Accepted direction for the MVP. The persistence layer is implemented; the S3 upload flow is still proposed. Parent: [system-architecture.md](system-architecture.md).

## 1. Decision

Video bytes go **directly from the browser to a private S3 bucket** through short-lived presigned URLs. FastAPI never receives video bytes. FastAPI owns:

- upload-session creation, authorization, quotas, and limits;
- the generated object key and the real S3 multipart `UploadId` (both server-side only);
- issuing presigned URLs for specific parts;
- verifying and completing the upload, idempotently;
- creating the analysis job **only after** S3 verification and a media probe.

Why: large videos would tie up API workers and memory, and direct upload adds part-level retry and resume. The cost is more client logic and S3 configuration, which this document specifies.

## 2. AWS facts this design relies on

Verify each item against current AWS documentation in plan Task 0.2 (spike) before implementation. Treat it as a checklist, not a source.

| Fact | Used for |
|---|---|
| Multipart part numbers are 1–10,000. Each part must be at least 5 MiB except the last, and at most 5 GiB. | Part-size and count validation. 16 MiB × 10,000 parts bounds the file at about 156 GiB, far above the product limit. |
| Parts can be uploaded in parallel and retried independently; re-uploading the same part number replaces it. | Concurrency and retry. |
| `ListParts` returns the parts S3 holds (paginated). | Server-side truth for resume and completion. |
| `CompleteMultipartUpload` can return HTTP 200 with an error in the body, and a repeat call after success fails with `NoSuchUpload`. | Completion error handling and idempotency. |
| Uncompleted multipart uploads keep their parts stored (and billed) until completed or aborted. A part upload in progress during an abort may still succeed. | Abort plus a confirmatory `ListParts`, and a lifecycle rule. |
| A lifecycle rule `AbortIncompleteMultipartUpload` with `DaysAfterInitiation` can clean up abandoned uploads. | Cleanup. |
| S3 supports per-part additional checksums (CRC32, CRC32C, SHA-1, SHA-256, CRC64NVME) chosen at `CreateMultipartUpload`, and rejects a part whose checksum header does not match its bytes. | Integrity verification. |
| The browser can read `ETag` from a cross-origin PUT response only if CORS `ExposeHeaders` includes `ETag`. | CORS config. |
| A presigned URL acts with the signer's permissions, and expires at the earlier of its `X-Amz-Expires` and the signing credentials' expiry. | IAM scope and renewal. |

### 2.1 Verification record (2026-11-27)

The AWS facts above were checked against the current [multipart upload overview](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpuoverview.html), [integrity and checksum guide](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity-upload.html), [UploadPart API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_UploadPart.html), [CompleteMultipartUpload API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_CompleteMultipartUpload.html), [HeadObject API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html), [ListParts API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListParts.html), [presigned URL guide](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html), and [S3 CORS guide](https://docs.aws.amazon.com/AmazonS3/latest/userguide/cors.html).

The most important checksum constraint is that **SHA-256 multipart uploads use composite checksums; S3 does not support a full-object SHA-256 checksum type for multipart uploads**. Create the multipart upload with `ChecksumAlgorithm=SHA256` and `ChecksumType=COMPOSITE`; sign the `x-amz-checksum-sha256` header into each presigned part URL; include each server-verified part checksum with its part number and ETag in `CompleteMultipartUpload`. `HeadObject(ChecksumMode="ENABLED")` can return the multipart checksum and `ChecksumType`, but its SHA-256 value is derived from part checksums and is not `SHA256(all_video_bytes)`. Compare it only against the expected composite checksum. For a single `PutObject`, the SHA-256 checksum is the full-object checksum.

If the browser supplies `CompleteUploadRequest.checksum_sha256`, treat it as an **expected whole-source digest**. Persist it as `expected_source_sha256`; for multipart, verify it while the worker streams the completed source object to its local temporary file. Do not pass that whole-file digest as S3's multipart SHA-256 checksum. The existing per-part checksums remain the S3-verified upload-integrity check.

**Local moto-server spike:** boto3 1.44.12 and moto 5.2.6. The server accepted bucket CORS configuration and its preflight response exposed `ETag` and `x-amz-checksum-sha256`; `ListParts(MaxParts=1)` paginated two parts correctly; botocore's generated presigned `UploadPart` URL included `host;x-amz-checksum-sha256` in `X-Amz-SignedHeaders`; and an aborted upload returned `NoSuchUpload` on confirmation. These are observations about moto, not proof of AWS parity.

Moto 5.2.6 did **not** validate a deliberately wrong part SHA-256, did not echo or return the part SHA-256 values, and accepted a request after its one-second presigned URL expiry. Checksum-based completion and `HeadObject` checksum results therefore could not be exercised against moto. The AWS SDK should still be used for `CompleteMultipartUpload` because it detects an embedded error in an HTTP 200 response. The in-flight-abort race and AWS IAM/CORS/checksum behavior remain unverified against a sandbox AWS bucket.

| Behavior | AWS documentation / design result | moto-server result |
|---|---|---|
| Multipart SHA-256 | Composite only; include per-part checksums in completion; part numbers start at 1 and are consecutive when checksums are used | Not implemented reliably: no checksum echo/list values; bad checksum accepted |
| Head checksum | Request `ChecksumMode=ENABLED`; multipart SHA-256 may be a composite value, not a whole-file digest | Not verified because moto omitted checksums |
| Presigned checksum header | SigV4 URL must sign the checksum header | botocore URL listed `host;x-amz-checksum-sha256` in signed headers |
| CORS / `ETag` | Expose response headers needed by the browser | Preflight returned allowed origin and both exposed headers |
| `ListParts` pagination | Follow `NextPartNumberMarker` until `IsTruncated` is false | Two one-part pages returned correctly |
| Expired URL | URL expires at configured expiry or signing credential expiry, whichever comes first | **Gap:** expired one-second URL still returned HTTP 200 |
| Abort confirmation | In-flight parts can finish after abort; wait for client requests and verify with `ListParts` | Aborted upload returned `NoSuchUpload`; race not simulated |
| Repeat completion / HTTP 200 error body | `NoSuchUpload` after success must reconcile with `HeadObject`; AWS SDK handles embedded 200 errors | Not verified with checksums; local emulator is not a parity source |

The design keeps the provisional choice of **moto** for fast deterministic tests, but tests must not claim coverage of signature expiry or checksum enforcement. Those require a real AWS sandbox test before production use.

## 3. Strategy and defaults (all configurable)

| Setting | Default | Notes |
|---|---|---|
| `UPLOAD_MULTIPART_THRESHOLD_BYTES` | 100 MiB | Below: one presigned `PutObject`. At or above: multipart. |
| `UPLOAD_PART_SIZE_BYTES` | 16 MiB | Must be at least 5 MiB. Fixed per session and returned to the client. |
| `UPLOAD_MAX_CONCURRENT_PARTS` | 3 | Client-side limit, returned in the session. |
| `UPLOAD_PART_URL_TTL_S` | 900 | Short. The client requests a new URL on expiry. |
| `UPLOAD_SESSION_TTL_S` | 24 h | The session expires after this; then abort. |
| `UPLOAD_MAX_BYTES` | open decision D-12 | Validated against the declared size at create **and** the actual size at complete. |
| `UPLOAD_MAX_DURATION_S` | open decision D-12 | Validated by the probe. |
| `UPLOAD_ALLOWED_CONTAINERS` | MP4, MOV, AVI (from the current README); open decision D-12 | Enforced by the probe, not by extension. |
| Checksum algorithm | SHA-256 per part (WebCrypto `crypto.subtle.digest`), multipart checksum type `COMPOSITE` | S3 validates each uploaded part; the object-level SHA-256 is composite, not the full-file digest. |
| Part retries | 4 attempts, exponential backoff with jitter | Retry only the failed part. |
| Lifecycle abort-incomplete | 1 day | Must be at least `UPLOAD_SESSION_TTL_S`. |

Part count = `ceil(size / part_size)` and must be ≤ 10,000. Otherwise the session is rejected (`UPLOAD_TOO_MANY_PARTS`).

## 4. API contract

All bodies are JSON. Responses never include the S3 key, the bucket name, or the S3 `UploadId`. `upload_id` is an opaque application ID.

### `POST /api/v1/uploads`

Request: `{"display_name": "event.mp4", "size_bytes": 734003200, "content_type": "video/mp4"}`.

The server checks the owner's quota (active sessions, bytes per day, active analyses) and the rate limit, that the declared size is ≤ max, and that the declared type is in the allow-list (a hint only). It then creates the `analysis` (`awaiting_upload`) and the `upload_session` (`created`), with key `uploads/{analysis_id}/source`. For multipart it calls `CreateMultipartUpload` with the checksum algorithm, SSE settings, and a fixed server-chosen `Content-Type`, and stores the real `UploadId` server-side.

Response `201`:

```json
{"upload_id": "up_…", "analysis_id": "an_…", "strategy": "multipart",
 "part_size": 16777216, "part_count": 44, "max_concurrency": 3,
 "checksum_algorithm": "SHA256", "expires_at": "2026-11-27T10:00:00Z"}
```

### `POST /api/v1/uploads/{upload_id}/part-urls`

Request: `{"parts": [{"part_number": 1, "size_bytes": 16777216, "checksum_sha256": "<base64>"}]}`, at most N parts per request.

The server checks ownership, that the state is `created` or `uploading`, that `1 ≤ part_number ≤ part_count`, that the size equals `part_size` (or the expected remainder for the last part), and the checksum format. It returns `[{part_number, url, expires_at, required_headers}]`. For `strategy = single` it accepts `part_number = 1` only and returns a presigned `PutObject` URL. The first call moves the session to `uploading`.

### `GET /api/v1/uploads/{upload_id}`

Returns the state and **server-verified** parts from `ListParts` (`[{part_number, size_bytes, etag, checksum}]`). The client uses this to resume after a reload or network loss and does not trust its local record over S3's.

### `POST /api/v1/uploads/{upload_id}/complete`

Header: `Idempotency-Key`. Body: `{"parts": [{"part_number", "etag", "checksum_sha256"}]}` (multipart), or `{"checksum_sha256"}` (single).

Verification (all must pass):

1. Ownership. The state is `uploading`, or `completing` or `uploaded` for a repeat call (see idempotency below).
2. Compare-and-set the state to `completing`, so concurrent completes are serialized.
3. `ListParts` across all pages: part numbers are exactly `1..part_count`, consecutive with no gaps, and each part's size is as expected.
4. The client's list matches S3's list on part number, ETag, and checksum. A mismatch returns `UPLOAD_PART_MISMATCH` with the part numbers to re-upload, and the state goes back to `uploading`.
5. `CompleteMultipartUpload` with the **server's** part list. Check the response body for an embedded error.
6. `HeadObject(ChecksumMode="ENABLED")`: the size equals the declared size and is ≤ max. For multipart, verify the checksum algorithm/type and the expected composite checksum; do not compare it to the whole-file SHA-256. If the client supplied a whole-source SHA-256, persist it and verify it during the worker's source download. For single-part upload, compare the full-object checksum here.
7. In one transaction: session `uploaded`, analysis `validating`, enqueue a `validate_upload` job, write an audit record.

On failure in steps 3–6, the session returns to `uploading` (retryable) or moves to `failed` (non-retryable, e.g. size over limit). After a terminal failure the object is deleted.

**Idempotency:** a repeat call with the same `Idempotency-Key`, or for a session already `uploaded`, returns the stored result. If step 5 succeeded but step 7 did not commit (a crash), the retry gets `NoSuchUpload` from S3. The server then reconciles with `HeadObject` on the generated key and continues at step 6. Completion never creates a second analysis or job.

### `DELETE /api/v1/uploads/{upload_id}`

`AbortMultipartUpload` (or delete the object for single or completed uploads), then `ListParts` to confirm nothing remains, retrying the abort if parts appear. Then session `aborted` and analysis `cancelled`. Idempotent. The browser cancels in-flight part requests first.

## 5. Upload session state machine

```mermaid
stateDiagram-v2
    [*] --> created
    created --> uploading: first part URL issued
    uploading --> completing: POST complete (CAS)
    completing --> uploading: part mismatch / retryable S3 error
    completing --> uploaded: verified + committed
    completing --> failed: size/limit violation (object deleted)
    created --> aborted: DELETE
    uploading --> aborted: DELETE
    created --> expired: session TTL
    uploading --> expired: session TTL (server aborts)
    uploaded --> [*]
    aborted --> [*]
    expired --> [*]
    failed --> [*]
```

A periodic sweeper aborts expired sessions. The S3 lifecycle rule is the backstop if the sweeper misses one.

## 6. Browser client behavior

- Slice the `File` into parts of `part_size` and hash each part with WebCrypto before requesting its URL. Do not hold more than `max_concurrency` parts in memory.
- Upload with at most `max_concurrency` parallel PUTs. On a network error or 5xx, retry **only** that part with backoff. On a 403 from an expired URL, request a fresh URL for that part and retry. A checksum-mismatch 400 means re-read and re-hash the part.
- Record `{part_number, etag, checksum}` from each successful PUT. The `ETag` must be exposed by CORS.
- **Resume:** keep `upload_id` (not URLs) in `sessionStorage`. After a reload, `GET /uploads/{id}` lists the verified parts, the user reselects the same file (checked by size and the hashes of re-read parts), and only the missing parts are uploaded.
- **Cancel:** abort in-flight requests, then `DELETE /uploads/{id}`.
- Never log, persist, or send presigned URLs to analytics or error trackers.

## 7. S3 and IAM controls

| Control | Requirement |
|---|---|
| Public access | Block Public Access on the bucket and account. No public ACLs or policies. |
| Transport | Bucket policy denies `aws:SecureTransport = false`. |
| Encryption | Default encryption (SSE-S3 or SSE-KMS; decision D-13). The KMS key policy must allow the API signer and the worker. |
| CORS | `AllowedOrigins`: the exact app origin(s) per environment, never `*`. `AllowedMethods`: `PUT` (upload), `GET`/`HEAD` (presigned playback and download). `AllowedHeaders`: exact `content-type` and `x-amz-checksum-sha256` headers required by the current signer. Exact names keep browser preflight behavior consistent across S3-compatible test endpoints. `ExposeHeaders`: `ETag`. A short `MaxAgeSeconds`. |
| API signer role | `s3:PutObject` and `s3:AbortMultipartUpload` on `uploads/*`. `s3:ListMultipartUploadParts` on `uploads/*`. `s3:GetObject` on `uploads/*` (HeadObject) and on `analyses/*` (presigned downloads). `s3:DeleteObject` on `uploads/*` and `analyses/*` (rejection and retention deletes). Nothing else. |
| Worker role | `s3:GetObject` on `uploads/*`. `s3:PutObject` and `s3:DeleteObject` on `analyses/*`. No presigning. |
| Lifecycle | `AbortIncompleteMultipartUpload` after 1 day (bucket-wide). Expiration on `uploads/` and `analyses/` matching the retention decision D-11. |
| Logging and audit | S3 server access logs or CloudTrail data events to a separate bucket (decision D-14). App audit rows for session create, complete, abort, start, download-URL issue, and delete. |
| Object keys | Generated only: `uploads/{analysis_id}/source`, `analyses/{analysis_id}/…`. The client filename is never used in a key. |
| Downloads | The API returns a presigned `GetObject` with `response-content-disposition` set to a generated filename, after an ownership check. TTL ≤ 15 min. Range requests are supported for video seeking. |

Infrastructure templates (bucket policy, CORS, lifecycle, IAM) belong in a proposed `infra/s3/` directory (plan Task 10). The repo holds no credentials or account IDs.

## 8. Post-upload verification (worker `validate_upload` job)

1. Download to a per-job temp dir; re-check the byte count.
2. Probe the real media (container, video stream present, codec, duration, fps, width and height, frame count if available) with a bounded-time probe. Tool decision D-15: ffprobe or PyAV. `imageio-ffmpeg` ships an ffmpeg binary but not ffprobe.
3. Enforce the allow-listed container and codec, max duration, max resolution, and that fps is present (or a declared fallback recorded as a quality warning).
4. Decode a preview frame and store it at `analyses/{analysis_id}/preview.jpg`.
5. On success the analysis becomes `ready`. On rejection: `failed` with `UPLOAD_REJECTED_{FORMAT|DURATION|RESOLUTION|CORRUPT}`, the source object is deleted, and the temp dir is removed.

## 9. Testing

The E2E and integration cases are UP-01 to UP-14 in [e2e-test-cases.md](../testing/e2e-test-cases.md). CI uses an S3-compatible local endpoint with the same CORS settings and needs no AWS account. One manual check before any real deployment runs the multipart path against a sandbox AWS bucket with the real IAM and CORS (plan Task 10).
