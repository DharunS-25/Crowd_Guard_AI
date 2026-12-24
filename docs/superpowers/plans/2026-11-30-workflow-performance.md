# Workflow Performance Implementation Plan

**Goal:** Drain eligible jobs reliably and remove unnecessary frame-loop overhead.
**Spec:** ../../architecture/workflow-performance-design.md (approved).
**Execution:** Inline in the existing feature checkout; preserve uncommitted work. No commits or live queue consumption without a separate operational step.

## Global constraints

Keep private S3, import boundaries, source-frame inference, tracking and risk semantics. No automatic weights download. No new runtime dependencies. All tasks below are explicitly assigned extensions to the original plan allowlists.

## Review focus

Missing model runtime must leave analysis attempts untouched; validation must still be claimable. Cancellation and lease loss must prevent publication. Readiness must not reveal secrets. Startup must stop only its children. Progress must distinguish offline from slow.

## Tasks and allowed files

1. Worker preflight and capability-aware claims: `apps/worker/crowdguard_worker/{preflight,runner}.py`, `packages/platform/crowdguard_platform/repositories/jobs.py`, corresponding worker/platform tests. Add `claim_next(job_types: tuple[str,...] | None = None)`; empty tuple claims nothing, omitted retains existing behavior. Preflight checks modules, weights file, configured bucket/region and temp disk; default offline, explicit `--check-s3` calls HeadBucket. CLI worker runs validation only until model prerequisites pass, rechecks every 30 seconds.
2. Bounded cancellation and timings: `apps/worker/crowdguard_worker/{control,analyze,validate_upload,probe}.py`, worker tests. Poll SQLite at most once per 10 calls or 250 ms at cooperative checkpoints; local cancellation every call. Force a persistent check before publishing. Throttle disk traversal separately. Log stage elapsed durations without source paths or credentials. Preserve source frames and result formats.
3. Local supervisor: `scripts/dev.py`, root `package.json`, `.env.example`, `README.md`, `tests/core/test_dev_supervisor.py`. Python standard-library supervisor loads `.env` through the existing installed dotenv, starts API/web/worker with workspace PYTHONPATH, logs to ignored var, terminates children on interruption or child failure, and refuses occupied ports. Commands: `.venv/Scripts/python scripts/dev.py` and `--check`.
4. Worker visibility: append-only platform migration/repository, worker runner, API runtime router, generated client, web API and workflow files, associated tests. Owner-scoped idle heartbeat every 5 seconds, offline after 20 seconds; API returns safe capability booleans and timestamp. UI polls independently, identifies offline/capability waits, retains stage staleness for active jobs.
5. Reconcile setup/status docs and run focused worker/platform/API/web checks. Record unavailable real-model baseline explicitly; benchmark only with existing authorized weights. Keep later compute tuning pending until measurements exist.

For each task: add meaningful regression assertions, observe failure, implement, run focused checks and record results here. No test uses AWS or model downloads.

## Progress

- [x] Task 1: capability-aware claims and offline model checks; broader storage preflight remains pending
- [x] Task 2: cancellation/disk gates and stage logs; detailed validation/download throughput remains pending
- [x] Task 3: supervisor added; check mode exercised, live startup/shutdown not yet exercised
- [x] Task 4: owner-scoped heartbeat and runtime API, generated client and monitor availability
- [ ] Task 5: focused checks and launcher documentation done; real model benchmark and live process lifecycle verification remain pending

Ruling: work in place because nearly the entire current product implementation is untracked and would be absent in a clean worktree. Preserve it and avoid staging or committing unrelated files.

Verification: 23 focused processing/repository tests passed, then 40 worker/repository/API runtime checks passed. Web: 20 tests passed; typecheck passed. Launcher check confirms missing torch/ultralytics/weights. Real inference benchmark and live stack startup remain unverified; no live jobs were consumed during implementation.

Ruling: cancellation's 250-ms bound applies at cooperative checkpoints; a blocking model call or S3 transfer cannot be interrupted by this gate. The gate guarantees a persistent check at the next checkpoint after the deadline.

Final review: fixed Unix process-group cleanup, checked model imports/load before enabling analysis claims, and replaced the offline suggestion when heartbeat says online. Four new regression tests pass, final TypeScript check and compileall pass, generated client is current. A supplementary analyses API test run made no progress after the four new tests and was interrupted; no pass is claimed for that run. No real AWS or model benchmark was executed. The initial 40-test worker/platform/runtime run and 20-test web run passed before the review fixes.
