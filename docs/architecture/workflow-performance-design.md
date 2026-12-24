# CrowdGuard Workflow Reliability and Throughput Design

**Status:** Approved by the user on 2026-11-30; implementation in progress
**Date:** 2026-11-30
**Scope:** Local single-video MVP; the existing FastAPI, React, SQLite, S3, and Python worker architecture.

## Intent

Make an uploaded video move predictably from private S3 storage through validation, zone mapping, analysis, and downloadable overlay results. Reduce avoidable processing overhead without changing the meaning of detections, temporal features, policy decisions, or risk labels. Make a missing or unhealthy worker visible before an operator waits on a queue.

## Current findings

The current implementation has a durable SQLite job queue and a long-running worker entry point, but no root command that starts the web app, API, and worker as one local workflow. The worker claims one job at a time. Analysis requires an explicitly configured YOLO weights file and the inference dependencies; neither the weights path nor PyTorch/Ultralytics is available in the current environment.

The local database snapshot on 2026-11-30 had three queued jobs, one validating analysis, and two queued analyses. A local process snapshot did not show a matching Python or Node service. These are operational blockers: algorithm changes alone cannot drain the queue.

There is also avoidable hot-loop work. `run_analysis` checks the analysis row in SQLite for cancellation on each decoded frame. A completed upload is downloaded and fully decoded during validation; analysis later downloads the same S3 source again, decodes it for detection/tracking, and decodes it again to render the annotated video. The existing status page infers staleness from analysis timestamps and cannot distinguish a stopped worker from an active but slow stage.

`docs/implementation-status.md` and some repository-entry documentation are dated 2026-11-26 and no longer match the worker, API, platform, and web code currently present. Reconcile their claims as part of implementation planning; do not treat that status note as a live inventory.

## Goals

- Give the operator one documented local start/check/stop workflow for web, API, and worker processes.
- Fail early with actionable, secret-safe diagnostics when the database, object store configuration, worker runtime, or model weights are unavailable.
- Show whether a worker is alive, when it last reported, which stage is active, and whether a job is making progress. Do not call a job stalled based only on an old analysis timestamp while the worker is healthy.
- Record duration and throughput for download, validation/probe, decode/detect/track, model inference, render/encode, and artifact upload so later optimization targets measured cost.
- Remove repeated database cancellation reads from the per-frame hot path while preserving prompt cancellation. Keep the current single-worker default until representative measurements justify more concurrency.
- Measure end-to-end time on the same representative video before and after any speed change. Preserve output alignment, evidence, risk policy, and result artifacts.

## Non-goals and anti-goals

- No camera-count expansion, RTSP, alert dispatch, or evacuation planning.
- No new risk thresholds, class mappings, fusion behavior, or safety claims.
- No automatic weight downloads, credential display, or public bucket access.
- No unmeasured frame skipping, lower-resolution inference, or change to tracker semantics.
- No increase in worker concurrency before checking CPU/GPU capacity, SQLite contention, memory, and temporary disk use.
- No durable local cache of uploaded footage in the first optimization pass. Its privacy, disk-quota, expiration, and multi-worker behavior need separate design if timings show S3 redownload is material.

## Approaches considered

1. **Worker operations only.** Add preflight and an easier way to start the worker. This addresses queue stalls but does not reduce per-video execution time.
2. **Compute tuning only.** Change decoding, model invocation, or concurrency. This may shorten runs, but the current runtime cannot run the configured model, and there is no trustworthy end-to-end baseline. It risks changing tracking or temporal output while the main queue remains stopped.
3. **Staged reliability and measured optimization (recommended).** Make readiness and job progress observable first, add stage timings, remove avoidable SQLite polling from the frame loop, then tune only stages that measurements show are material. This unblocks the existing workflow and creates evidence for safe speed changes.

The requested outcome delegates the implementation choices, so this design selects approach 3, with one-worker concurrency and unchanged analysis semantics as defaults.

## Proposed workflow

```text
Start/check local services
  ├─ API + database readiness
  ├─ worker readiness (runtime, weights path, S3 configuration, temp space)
  └─ web readiness
        ↓
Browser upload → private S3 → worker validation → ready preview
        → operator maps zones → queued analysis → worker stages
        → registered artifacts → results and overlay
```

### Readiness and operations

- Add a local stack command that starts the existing web, API, and worker processes, captures separate logs, and stops child processes on interruption. It must not install packages, fetch weights, or change cloud resources.
- Add a preflight command shared with worker startup. Report checks as pass/fail with remediation: required Python modules, an existing configured weights file, database initialization and write access, configured private S3 bucket/region, and writable temporary storage with available space. Never print credentials, presigned URLs, object keys, or weights contents.
- Keep preflight offline by default. An explicit `--check-s3` option may issue a read-only bucket access check to catch invalid credentials, region, or permissions; it must not list, upload, or delete objects.
- Treat missing model runtime or weights as a worker readiness failure before it claims analysis jobs. Validation-only jobs may still run when the S3, database, OpenCV, and media-probe prerequisites are present.
- Add an idle worker heartbeat distinct from per-job lease heartbeats. The API exposes only a safe aggregate readiness/age signal; it does not expose process IDs, owner IDs, or internal paths. The operator can still upload and map zones while the worker is offline, but the UI must say queued processing will wait for it.
- Keep one analysis job at a time by default. Any future concurrency setting is bounded and disabled unless an operator configures it after a representative benchmark.

### Progress and performance visibility

- Persist or log stage start/end timestamps and frame throughput using existing stage names where possible. Capture queue wait separately from worker execution time.
- The monitor should distinguish `waiting for worker`, `worker starting`, `active stage`, `no recent job progress`, `ready for zones`, and terminal states. Show the last worker heartbeat and the most recent stage update.
- Do not show a numeric ETA until there are enough completed samples for the same relevant stage and video-size range. Otherwise show elapsed time and the current measured rate.
- Keep progress writes bounded. Do not add one database write per frame.

### Low-risk processing optimization

- Replace the per-frame SQLite cancellation query with a time/frame-bounded check. The worker still checks its local cancellation signal on each frame, while it polls persistent analysis state at least once every 10 frames or 250 ms, whichever comes first. The measured maximum cancellation delay must remain within that bound.
- Preserve one inference per source frame, frame timestamps, ByteTrack ordering, feature windows, and the second render pass in this first change. Do not trade correctness for apparent speed.
- After the worker can execute the actual configured model and stage metrics exist, profile the repeated source download, full validation decode, per-frame detector call, render/encode pass, and artifact uploads. Propose only the largest measured bottleneck for the next optimization, with a before/after comparison on identical input and configuration.

## Constraints

- Keep the dependency direction in `repository-structure.md`; the API must not import OpenCV or model code.
- Keep generated S3 keys, private-bucket controls, checksum verification, upload idempotency, per-job temp directories, leases, and retry cleanup.
- Keep risk and feature contracts in `risk-assessment.md`; no model may silently download weights or turn missing evidence into LOW.
- Respect the current plan's allowed-file lists. Add a bounded performance task and its file allowlist to the plan before changing implementation files. Shared contracts or migrations require their own explicit task.
- Preserve uncommitted work already in the working tree. Do not commit user footage, weights, databases, `.env`, or credentials.
- Verification commands and performance numbers must be reported only if actually run. Real model measurements require the user-provided weights and a working inference runtime.

## Acceptance criteria for the first implementation slice

- A single documented local command starts the web, API, and worker, and interruption stops the processes that command started.
- Preflight identifies missing YOLO/PyTorch/weights before an analysis job is claimed, while still allowing validation jobs when their narrower prerequisites exist.
- The monitor differentiates worker-offline queue wait from active worker progress without exposing secrets or internal identifiers.
- On the same 30-fps test input, database cancellation reads during detection are reduced by at least 90% versus the current once-per-frame path, and cancellation is observed within 250 ms or 10 frames, whichever is sooner.
- For end-to-end speed, record a baseline and post-change stage timings on the same authorized representative video. Do not claim a speedup unless the measured total worker execution time improves and output contracts remain unchanged.

## Decisions left to the builder after approval

- Select the smallest cross-platform local process supervisor that does not add a runtime dependency, or document a Windows-first PowerShell command if cross-platform operation adds unnecessary complexity.
- Use a local DB heartbeat repository and a minimal API status response; decide whether a migration is needed after reading the current schema.
- Choose the timing storage format so stage diagnostics do not require changing shared result contracts.
- Add deterministic coverage for throttled cancellation and worker readiness, but do not use real AWS or real weights in automated checks.

The builder review raised whether startup should call S3. This design resolves it: no network request on normal startup; only the explicit read-only `--check-s3` mode contacts the configured bucket.
