# Acceptance test coverage

The acceptance specification has 54 IDs. The Playwright suite currently has 33 browser tests covering 36 IDs. Its API and S3 boundaries are intercepted by `FakeCrowdGuardHarness`; these tests verify browser behavior and the upload/results client, but they do not exercise the live FastAPI process, worker process, or a real AWS bucket.

## Browser tests

`specs/crowdguard-ui.spec.ts` covers:

- **Upload:** UP-01–UP-07, UP-10–UP-14, UP-16
- **Processing UI:** PR-01–PR-03, PR-05–PR-09
- **Models:** MD-01, MD-05, MD-08
- **Overlay/player:** OV-05, OV-06
- **Downloads:** DL-01, DL-03, DL-04
- **Isolation:** IS-01–IS-05
- **Cleanup:** CL-05

The tests use generated synthetic media and deterministic fakes; they never download model weights or include real video.

## API, worker, core, and infrastructure tests

The remaining acceptance IDs are exercised at the service or component boundary by these tests:

| IDs | Verification location |
|---|---|
| UP-08, UP-09 | `apps/api/tests/test_uploads_api.py`: multipart part verification and completion reconciliation after database commit loss |
| UP-15 | `tests/core/test_infra_templates.py::test_up15_local_cors_preflight_accepts_only_the_configured_origin` against local Moto when configured |
| PR-04 | `apps/worker/tests/test_runner.py`: retry limits, new run IDs, and abandoned-prefix cleanup |
| MD-02, MD-03, MD-04, MD-06, MD-07 | `tests/core/test_adapters.py` and `tests/core/test_policy.py`: missing/tampered model artifacts, isolated inference errors, schema mismatch, disagreement, and invalid features |
| MD-09 | `tests/core/test_processing_service.py`: capacity source requirement and null occupancy ratio |
| OV-01–OV-04 | `tests/core/test_overlay.py`: manifest coverage, window boundaries, unknown/tail styling, palette pixels, and banner |
| DL-02 | `apps/worker/tests/test_analyze.py::test_analysis_writes_consistent_results_csv_overlay_and_video` |
| CL-01 | `apps/api/tests/test_uploads_api.py::test_upload_sweeper_aborts_expired_multipart_sessions_idempotently` |
| CL-02 | `apps/worker/tests/test_analyze.py`: failure, cancellation, and cleanup cases |
| CL-03 | `apps/api/tests/test_analyses_api.py`: analysis deletion and retention cases |
| CL-04 | `tests/core/test_infra_templates.py::test_cl04_templates_keep_the_required_bucket_guardrails` |

Other API ownership, quota, zone validation, artifact-enum, and audit assertions are in `apps/api/tests/test_uploads_api.py` and `apps/api/tests/test_analyses_api.py`.

## Still requiring an operator

The sandbox AWS multipart checklist in `infra/s3/README.md` has not been run. Local Moto results do not establish AWS behavior for checksum enforcement, URL expiry, IAM policy evaluation, or production CORS. A live worker-backed Playwright journey is also not part of this mocked-browser suite; use the API and worker integration suites above until the deployment runner is available.
