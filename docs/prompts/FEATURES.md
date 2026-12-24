# CrowdGuard AI feature list and agent commands

**CG-01 through CG-12 are complete.** The [indoor pilot review](../testing/indoor-pilot-readiness.md) supports supervised review of authorized recordings. Operational use and public release remain on hold.

**CG-13, CG-14, CG-16, CG-17, CG-18 and CG-27 are implemented and tested** for recorded video. See the [parallel concert comparison](../testing/concert-parallel.md). GPU pairing and exact crop reuse remain opt-in. Dense crowd undercounting remains a release blocker.

## Run a batch of two or three features

Paste this into Codex or Claude Code with the repository open.

```text
Read docs/prompts/FEATURES.md. Use two agents for independent work on up to three eligible unchecked items. Give each agent exclusive file ownership. Where tasks depend on one another, assign one agent independent tests or evidence review. Verify combined changes before accepting dependent work. Stop when the queue is complete.
```

For the next session, paste this reusable command. It works after an interruption too.

```text
Read docs/prompts/FEATURES.md. Complete the next two eligible tasks in order, starting with any in-progress task. For each ID, check prerequisites, report scope, implement, test and update its checklist and evidence before continuing. Stop on a blocker, a failed check that remains unresolved, or the end of the queue. Do not skip ahead.
```

From PowerShell, start a batch from the repository root.

```powershell
$tasks = 'up to three eligible unchecked tasks with two agents working on independent files'
codex.exe "Read docs/prompts/FEATURES.md. Execute $tasks in order. Verify each ID and record its evidence before continuing. Stop on a blocker or after the last listed ID."
```

For an independent review, replace the ID in this read-only prompt.

```text
Review CG-01 against docs/prompts/FEATURES.md. Inspect the diff, tests and recorded evidence. Check ownership, backwards compatibility, data quality and regressions. Report findings with file and line references, failed or missing checks and a pass or revise verdict. Do not edit files or start another task.
```

## Already available

Inventory checked against commit `181a3212`. These are existing capabilities, not new tasks.

| Area | Current behavior |
|---|---|
| Video intake | Private S3 single and multipart uploads, checksums, resume, validation, ready-video list and preview |
| Zone setup | Manual polygons, automatic suggestions, measured floor area, expected direction and documented occupancy limits |
| Processing | Parallel worker processes, job leases and heartbeats, indoor person detection, tracking and per-zone temporal measurements |
| Risk review | Low, Caution, High and Critical density tiers under the experimental policy, explicit insufficient data, annotated playback and downloadable evidence |
| Live monitor | In-progress uploaded recordings, zone readings, escalation tones, optional local voice and desktop messages |
| Forecasting | Experimental count direction and time-to-limit projections, comparison with later tracked counts and missed crossings |
| Incident workflow | Automatic MP4 clips in a private ZIP, replay, persistent notes, review status and shift handoff |

**Scope today.** The monitor follows uploaded videos. The capacity outlook requires a documented limit. Forecasts do not set severity, generate emergency instructions or establish safety.

## Rules for each task

1. Read [CLAUDE.md](../../CLAUDE.md), [agent boundaries](../../.claude/rules/agent-boundaries.md), the applicable area rules and the [implementation plan](../superpowers/plans/2026-11-26-crowdguard-product-architecture.md). Inspect `git status --short --branch` and preserve unrelated edits.
2. Assign one work area per agent. Parallelize independent work when requested. Reserve shared contracts, migrations and the checklist for a single owner. Mark active IDs **In progress**. On interruption record the last passing check and next step. Leave unfinished items unchecked and record concrete blockers.
3. Only edit the selected task's listed paths plus this checklist and its evidence log. Paths are relative to the repository root. A named test or report file may be created by its task. Keep contracts, generated clients and migrations inside their assigned tasks. Follow the existing approval rules for changes outside scope.
4. Keep histories isolated by analysis, run, camera and zone. Never use future observations for predictions. Preserve unknown states, policy provenance, old artifacts, CLI flags and CSV meanings. Keep candidate models in offline evaluation until separately approved.
5. Use deterministic tests and local fixtures. No real AWS writes, notifications to other people, deployment, model downloads or private media in CI. Use authorized recordings only for explicitly requested local benchmarks. Keep media, weights, databases, signed URLs and credentials out of Git and reports.
6. Run the listed checks and inspect the diff. Record actual outcomes and skips. Tick `[x]` only when acceptance criteria pass. Continue only to the next ID in the requested batch after verifying its prerequisites. Individual prompts below stop after one ID. Report limitations and the next eligible ID. Commit or push only when requested.

## Ordered queue

| Done | ID | Feature | Requires |
|---|---|---|---|
| [x] | CG-01 | [Repeatable capacity benchmark](../testing/capacity-benchmark.md) | Existing v1 results |
| [x] | CG-02 | Explain missed and late warnings | CG-01 |
| [x] | CG-03 | [Sudden accumulation forecast experiment](../testing/capacity-candidates.md) | CG-01, CG-02 |
| [x] | CG-04 | [Independent indoor evaluation protocol](../testing/indoor-capacity-validation.md) | CG-03 |
| [x] | CG-05 | [Two-video performance profiler](../testing/parallel-benchmark.md) | CG-01 |
| [x] | CG-06 | [Faster processing with output parity](../testing/parallel-benchmark.md#cg-06--faster-overlay-drawing) | CG-05 |
| [x] | CG-07 | [Clear worker health and stalled-job recovery](#cg-07-verification) | Existing runtime and queue APIs |
| [x] | CG-08 | [Zone setup quality checks](#cg-08-and-cg-09-verification) | Existing zone editor |
| [x] | CG-09 | [Unified incident and capacity timeline](#cg-08-and-cg-09-verification) | CG-02 |
| [x] | CG-10 | [Accessible monitor and replay controls](#cg-10-and-cg-11-verification) | CG-07, CG-09 |
| [x] | CG-11 | [Full workflow regression suite](#cg-10-and-cg-11-verification) | CG-06 through CG-10 |
| [x] | CG-12 | [Release readiness and evidence review](../testing/indoor-pilot-readiness.md) | CG-01 through CG-11 |

The queue is the default order. An explicit task ID can select an independent task when its prerequisites are met. Copy any command below into an agent chat.

### CG-01 · Repeatable capacity benchmark

> Read docs/prompts/FEATURES.md and execute CG-01 only. Build a local evaluator for capacity.v1 using saved results and synthetic fixtures. Report warning coverage, false warnings, lead time and incomplete observations. Stop after documenting and testing the baseline.

- **Edit** `scripts/evaluate_capacity.py`, `tests/core/test_evaluate_capacity.py`, `docs/testing/capacity-benchmark.md`.
- **Done when** the evaluator accepts local results, groups by recording and zone, identifies a crossing only from consecutive valid below-limit and at-limit readings, and matches warnings to their next crossing within the forecast horizon. Count each crossing once. Report duplicate warnings, initial above-limit readings, missing limits and incomplete follow-up separately. Do not count unscorable examples as correct.
- **Check** run the new evaluator tests and `tests/core/test_capacity.py`. Include synthetic examples for one timely warning, one false warning, a missed crossing, an incomplete tail, a gap and overlapping warnings. Document the runnable CLI. Keep hypothetical limits in a separate simulation output.

### CG-02 · Explain missed and late warnings

> Read docs/prompts/FEATURES.md and execute CG-02 only. Explain each missed crossing in Capacity review and the downloadable brief using the recorded pre-crossing evidence. Keep levels, alerts and source files unchanged.

- **Edit** `apps/web/src/features/results/capacity.ts`, `apps/web/src/features/results/ResultsPanel.tsx`, `apps/web/src/features/results/windowSync.test.ts`, `tests/e2e/specs/crowdguard-ui.spec.ts`, `tests/e2e/support/fake-crowdguard.ts`.
- **Done when** review distinguishes warm-up, a non-rising latest count, inconsistent trend, incomplete evidence and an expired forecast. Show an unknown reason when evidence cannot distinguish causes. Link to the relevant source time. Verify agreement with CG-01 on shared cases.
- **Check** Web and browser `CP-`. Test older recordings without forecasts and isolate multiple zones with identical timestamps.

### CG-03 · Sudden accumulation forecast experiment

> Read docs/prompts/FEATURES.md and execute CG-03 only. Compare a short-history accumulation candidate with capacity.v1 and an unchanged-count baseline offline. Measure the trade-off between earlier warnings and false positives. Leave the shipping estimator untouched.

- **Edit** `scripts/compare_capacity_forecasts.py`, `tests/core/test_compare_capacity_forecasts.py`, `docs/testing/capacity-candidates.md`.
- **Done when** the candidate uses only prior and current valid counts, elapsed video time and explicitly available flow features. Compare on identical eligible observations. Include jumps, stable near-limit counts, reversals, detector dropouts and recovery. Prove that editing future data cannot change earlier predictions. Report coverage, false warnings per zone-hour, missed crossings and lead-time distribution with denominators.
- **Check** run the new comparison tests and CG-01 tests. Treat the studio and hall clips as exploratory examples. Do not tune on them and present them as independent validation.

### CG-04 · Independent indoor evaluation protocol

> Read docs/prompts/FEATURES.md and execute CG-04 only. Write the annotation and held-out evaluation protocol needed to decide whether the accumulation candidate should advance. Keep this task documentation-only.

- **Edit** `docs/testing/indoor-capacity-validation.md`.
- **Done when** the protocol defines permission and retention, measured limits and provenance, frame timestamps, independent count labels, ambiguous and occluded frames, second review, disagreement resolution, event and venue splits, leakage checks, and proposed acceptance criteria awaiting owner approval. Separate count accuracy from crossing prediction and severity validation.
- **Check** review links and an example annotation against the [risk boundary](../architecture/risk-assessment.md). No product tests or training. Missing real labels remain a limitation.

### CG-05 · Two-video performance profiler

> Read docs/prompts/FEATURES.md and execute CG-05 only. Build a reproducible local benchmark that runs two independent full recordings concurrently, measures bottlenecks and compares sequential execution. Keep the operational database and queue untouched.

- **Edit** `scripts/benchmark_parallel.py`, `tests/core/test_parallel_benchmark.py`, `docs/testing/parallel-benchmark.md`.
- **Done when** the benchmark uses isolated storage, records detector version, frame counts, wall time, processing overlap, throughput, video duration and stage timings where observable. Distinguish decode and inference from overlay encoding, incident packaging and publication. Label combined or unavailable timings honestly. Separate assessment-to-display latency from video processing time.
- **Check** run the benchmark tests with generated media and two workers. Verify independent tracker state, nonzero overlap, complete decoded outputs and cleanup after failure. Document the command for an authorized real-video comparison.

### CG-06 · Faster processing with output parity

> Read docs/prompts/FEATURES.md and execute CG-06 only. Use the CG-05 profile to optimize one measured bottleneck. Compare the same inputs and settings before and after. Keep only changes supported by the measurements.

- **Edit** `apps/worker/crowdguard_worker/analyze.py`, `apps/worker/crowdguard_worker/incidents.py`, `crowdguard/indoor_detection.py`, `apps/worker/tests/test_performance.py`, `apps/worker/tests/test_analyze.py`, `tests/core/test_indoor_detection.py`, `docs/testing/parallel-benchmark.md`. Owner-approved additions are `crowdguard/overlay.py` and `tests/core/test_overlay.py`.
- **Done when** repeated measurements show the improvement and report variability. Verify decoded frame counts, track and count parity, zone windows, risk tiers, warning times, clip spans, cancellation and memory limits. Do not silently reduce resolution, sample frames or replace weights. If no improvement survives verification, report the negative result.
- **Check** run the listed test files, CG-05 benchmark and boundaries. Compare decoded frames and structured results rather than encoded file bytes.

### CG-07 · Worker health and stalled jobs

> Read docs/prompts/FEATURES.md and execute CG-07 only. Make the workflow page distinguish queue waiting, worker offline, missing progress and a running analysis. Use existing runtime and state responses and show one useful recovery action.

- **Edit** `apps/web/src/features/workflow/WorkflowPage.tsx`, `apps/web/src/features/workflow/workflow.ts`, `apps/web/src/features/workflow/workflow.test.ts`, `apps/web/src/styles.css`, `tests/e2e/specs/crowdguard-ui.spec.ts`, `tests/e2e/support/fake-crowdguard.ts`.
- **Done when** an API outage cannot masquerade as an offline worker, fresh progress clears stale notices and repeated refreshes never start duplicate work. Do not infer an S3 failure from elapsed time alone.
- **Check** Web and new browser `WH-` cases for queued, validating, processing, offline, reconnect and completed states.

### CG-08 · Zone setup quality checks

> Read docs/prompts/FEATURES.md and execute CG-08 only. Add a compact pre-analysis summary for automatic and manual zones. Explain which outputs are available before the user starts processing.

- **Edit** `apps/web/src/features/zones/ZoneEditor.tsx`, `apps/web/src/features/zones/suggestions.ts`, `apps/web/src/features/zones/suggestions.test.ts`, `apps/web/src/styles.css`, `tests/e2e/specs/crowdguard-ui.spec.ts`, `tests/e2e/support/fake-crowdguard.ts`.
- **Done when** every zone shows whether area, capacity and direction have usable inputs. Explain the effect of missing measurements. Do not invent physical area, infer a limit from pixels, or block count-only analysis. Keep the existing source requirements.
- **Check** Web and new browser `ZQ-` cases for incomplete, invalid, mixed and fully documented zones, including keyboard navigation.

### CG-09 · Unified recording timeline

> Read docs/prompts/FEATURES.md and execute CG-09 only. Add one filterable timeline next to the existing player for risk escalations, capacity warnings and missed crossings. Keep predictions visually distinct from observed risk events.

- **Edit** `apps/web/src/features/results/**`, `apps/web/src/styles.css`, `tests/e2e/specs/crowdguard-ui.spec.ts`, `tests/e2e/support/fake-crowdguard.ts`.
- **Done when** selecting a zone and event type jumps to the correct video time, preserves notes and supports older results. An unconfirmed prediction must never create a severity incident. Keep signed URLs in memory only.
- **Check** Web and browser `IR-`, `CP-` and new `TL-` cases. Include simultaneous events, a short clip, no predictions and expired playback links.

### CG-10 · Accessible monitor and replay

> Read docs/prompts/FEATURES.md and execute CG-10 only. Make live alerts and replay usable without sound, color or a mouse. Preserve the existing opt-in audio and voice behavior.

- **Edit** `apps/web/src/features/workflow/LivePage.tsx`, `apps/web/src/features/workflow/live.css`, `apps/web/src/features/workflow/liveAlerts.test.ts`, `apps/web/src/features/results/**`, `apps/web/src/styles.css`, `tests/e2e/specs/crowdguard-ui.spec.ts`, `tests/e2e/support/fake-crowdguard.ts`.
- **Done when** controls have names, meaningful focus order and visible focus. Announce new events once, keep text available when audio is blocked, and avoid repeated announcements during polling. Verify narrow screens and zoom.
- **Check** Web and new browser `AX-` cases plus `CP-` and `IR-`. Record any manual assistive-technology checks that remain outstanding.

### CG-11 · Full workflow regression suite

> Read docs/prompts/FEATURES.md and execute CG-11 only. Add a repeatable two-recording regression suite from upload through review, including failure recovery and checks for cross-run data leakage.

- **Edit** `tests/e2e/specs/**`, `tests/e2e/support/**`, `tests/fixtures/generate_videos.py`, `apps/worker/tests/test_analyze.py`, `apps/api/tests/test_analyses_api.py`, `docs/testing/e2e-test-cases.md`.
- **Done when** tests cover upload and resume, validation, both zone modes, concurrent analysis, monitor warnings, silent fallback, playback, clips, notes, handoff, cancellation and cleanup. Test that another owner cannot access artifacts or notes. Identify mocked paths separately from real worker runs.
- **Check** run the affected Python test files, Web, new browser `WF-` cases and the existing browser suite. Record skips, fixture assumptions and temporary storage cleanup.

### CG-12 · Release readiness review

> Read docs/prompts/FEATURES.md and execute CG-12 only. Audit the prior task evidence and write an indoor pilot readiness report. Separate demonstrated behavior, experimental results and remaining blockers. Do not deploy or promote a model.

- **Edit** `docs/testing/indoor-pilot-readiness.md`.
- **Done when** the report links each claim to a test or benchmark, identifies missing labels and venue approvals, lists limitations and rollback steps, and names the checks still needed before public use.
- **Check** documentation and evidence links only. No product changes, deployment or new training.

## Parallel recorded-video pilot

Use two independent workstreams, one for worker performance and one for the dashboard. A single integrator owns shared contracts, generated types, validation, evidence and this checklist. IDs outside this batch are reserved.

- [x] CG-13 · Opt-in paired GPU inference with separate per-recording trackers and a single-frame fallback. Test concurrent requests, numeric differences and measured throughput.
- [x] CG-14 · Gate additional job slots on available resources and exercise recovery when resources return.
- [x] CG-16 · Reuse inference only for exact repeats. Preserve frame order, timestamps, tracking and every output window.
- [x] CG-17 · Save reviewed camera layouts and explicitly confirm compatibility and measurement sources before reuse.
- [x] CG-18 · Queue overlapping voice alerts by priority and check actual speech completion, visual fallback and cleanup.
- [x] CG-27 · Flag potential darkness, blur, obstruction and view changes during validation without assigning severity.

Agent command for each ID

```text
Read docs/prompts/FEATURES.md. Execute only <ID> in the parallel recorded-video pilot. Use its scope below. Test failure and fallback paths, report exact commands and compare both simulated concert videos with the original polygons and detector. Do not promote an experimental setting or edit unrelated files.
```

CG-13/14/16 own indoor inference and processing under `crowdguard/`, worker runner and analysis, `scripts/dev.py`, their tests and documented configuration. CG-17/18/27 own the web app and browser tests. The integration task covers `crowdguard/camera_quality.py`, worker validation, analysis and zone contracts, API preview service, canonical zone serialization, generated API client, related tests and documentation. Keep source videos and run artifacts local.

## Dense crowd counting and Critical detection

- [x] **Simulation comparison complete** · The opt-in indoor refinement reduced full-concert mean absolute count error from 5.09 to 2.91 people per zone-second. Critical recall rose from 37/90 to 82/90 with zero false Critical windows. Both clips finished in 361.75 s versus 399.02 s, though the short clip took 7.14 s longer. All 14 announcements completed. See [dense concert results](../testing/dense-concert.md) for false alarms, timing and the overlapping footage limitation. Independent venue validation remains open.

Use this command for the focused task.

```text
Use two agents in parallel. One owns the experimental indoor detector and its core tests. One owns the offline matched-count evaluator and tests. The integrator owns worker analysis, integration tests, configuration and evidence. Run both full clips concurrently against the prior paired baseline. Do not invent counts from heads, tune policy thresholds, change zones, or treat overlapping footage as independent validation.
```

Scope includes `crowdguard/indoor_detection.py`, `crowdguard/dense_detection.py`, `scripts/compare_dense_counts.py`, their core tests, `apps/worker/crowdguard_worker/analyze.py`, its tests, `.env.example`, this checklist, architecture, plan and test documentation.

## Verification commands

Run from the repository root in PowerShell. Use the relevant subset for the selected ID. Test files and browser prefixes labeled new are created by that task.

**Python** runs the configured local suite. For a focused run, append the test paths named in the selected task.

```powershell
.venv/Scripts/python.exe -m pytest -q --tb=short -rs
```

**Web**

```powershell
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
```

**Browser** uses local fixtures. Replace `CP-` with one named prefix per invocation. Confirm that at least one test was selected.

```powershell
npm.cmd --prefix tests/e2e test -- --grep CP-
npm.cmd --prefix tests/e2e test
```

**Boundaries and generated contracts**

```powershell
$env:PYTHONPATH = ".;packages/contracts;packages/platform;apps/api;apps/worker"
.venv/Scripts/lint-imports.exe
.venv/Scripts/python.exe packages/api-client/generate.py --check
git diff --check
git status --short --branch
```

## Later phases requiring separate design or approval

Keep these outside the automatic queue. See [phases 3–6](../superpowers/plans/2026-11-26-crowdguard-product-architecture.md) for prerequisites.

- **Validated four-tier severity model** requires sourced venue rules, independent labels, event-level holdouts, calibration and human approval.
- **Public deployment** requires authenticated identities, roles, ownership enforcement, abuse controls and security review.
- **RTSP and multi-camera monitoring** requires source health, synchronization, calibration, overlap handling and a reviewed alert workflow.
- **External notification delivery** requires approved recipients, acknowledgement, retry behavior and audit controls.
- **Evacuation research** requires a venue graph, accessibility constraints, simulations and expert review. Keep recommendations for human review.

## Evidence log

### CG-13, CG-14, CG-16, CG-17, CG-18 and CG-27

Two agents worked in parallel on the worker and dashboard. Integration covered
the contracts, validation, ownership, persistence and [concert trials](../testing/concert-parallel.md).
Both recordings completed in 399.02 s versus 593.58 s locally. The scheduler
resumed the second slot and the jobs shared 105 GPU calls. Zero exact crops
repeated. Both saved-map review and the quality-check fallback were exercised.

All 576 zone counts and levels matched the prior results. Simulated reference
band agreement stayed at 81.25% and only 54 of 135 reference Critical windows
were reported Critical. All 14 announcements finished, including two retries.
The slowest successful Caution start took 16.25 s. One of 12 double tones
was confirmed only on replay. These results cover two overlapping simulations
and exclude S3 time. Preserve the experimental label and supervised review.

Append one row per attempt. Keep private paths, media, credentials and signed links out of this file.

| ID | Outcome | Files changed | Checks run and results | Limitations or blocker | Next step |
|---|---|---|---|---|---|
| CG-01 | Complete | `scripts/evaluate_capacity.py`, `tests/core/test_evaluate_capacity.py`, [benchmark report](../testing/capacity-benchmark.md), this checklist | 31 tests passed. Verified source checksums and four saved artifacts. Simulation covered 1 of 6 crossings with 2 s lead time. | Original runs lacked limits. Simulated comparisons use tracked counts without independent labels. | CG-02 · Explain missed and late warnings |
| CG-02 | Complete | `capacity.ts`, `ResultsPanel.tsx`, `windowSync.test.ts`, `crowdguard-ui.spec.ts`, this checklist | Web typecheck and build passed. 54 unit tests and 3 browser cases passed. All 911 event comparisons across 4 saved results and 100 synthetic cases matched CG-01. | Used saved video and result artifacts in offline replay. Original runs had no limits. No new inference or live alarm changes. | CG-03 · Sudden accumulation forecast experiment |
| CG-03 | Complete · offline only | `scripts/compare_capacity_forecasts.py`, `tests/core/test_compare_capacity_forecasts.py`, [comparison report](../testing/capacity-candidates.md), this checklist | 48 tests passed. Independently verified all three methods on the saved Studio and Hall trajectories. Coverage rose from 1/6 to 2/6. Accuracy fell from 33/44 to 31/44 with four false warnings. | Original limits absent. Hypothetical replay uses tracked counts. No independent validation or promotion. | CG-04 · Independent indoor evaluation protocol |
| CG-04 | Protocol complete · validation pending | [Protocol and archive replay](../testing/indoor-capacity-validation.md), this checklist | Checked example timing, reviewers, missing limit, links and risk boundary. Decoded four archive videos. Two calculations agreed across 88 decisions. CG-01 got 72 correct and CG-03 got 55. Both missed 9/9 crossings. | Simulated limit and archive tracks only. No adjudicated counts, approved limits, product tests, training or promotion. | CG-05 · Two-video performance profiler |
| CG-05 | Complete | `scripts/benchmark_parallel.py`, `tests/core/test_parallel_benchmark.py`, [report](../testing/parallel-benchmark.md), this checklist | 4 tests passed. Two RTX trials in opposite order averaged 120.73 s sequential and 85.90 s parallel. All 571 frames, 84 windows and two incident clips verified per pair. Track and measurement digests matched. | Local storage, no queue, S3 or display latency. Initial Intel trial stopped and excluded. | CG-06 · Optimize one measured bottleneck with parity |
| CG-06 | Complete | `crowdguard/overlay.py`, `tests/core/test_overlay.py`, `apps/worker/tests/test_analyze.py`, [benchmark report](../testing/parallel-benchmark.md#cg-06--faster-overlay-drawing), this checklist | 55 tests passed. Five import rules held and generated client current. Two RTX trials averaged 79.54 s versus 85.90 s. All 571 frames, 84 windows, 7 escalation events and 2 clips matched. | Local pair only. No sourced capacity warnings or independent accuracy labels. Extra drawing threads discarded. | CG-07 · Worker health and stalled jobs |
| CG-07 | Complete | Workflow page, state helper and tests, styles, browser spec and fake API, this checklist | Web typecheck, 59 unit tests, build and 4 WH browser cases passed. Isolated two-worker queue recovered Studio after lease expiry. Hall ran concurrently. Both finished once. | Simulated interruption, local storage. Recovery uses existing lease handling. Refresh reads state only. | CG-08 · Zone setup quality checks |
| CG-08 | Complete | Zone editor, suggestions and tests, styles, browser spec, this checklist | Web checks and 3 ZQ cases passed. Validated all eight original zones before running two workers. | Original zones lack limits and directions. Source text is checked for presence and format only. | CG-09 · Recording timeline |
| CG-09 | Complete | Results panel, timeline component and event logic, window tests, styles, browser spec, this checklist | 63 web tests, typecheck, build and 12 targeted Chrome cases passed. All seven timeline events matched live snapshots and clip manifests. | Local worker run. Capacity events and link expiry tested with fixtures. | CG-10 · Accessible monitor and replay |
| CG-10 | Complete | Live monitor, results panel, styles and browser spec | Web typecheck, 63 unit tests and build passed. Seven AX, CP and IR checks passed in Chrome. | Simulated audio denial, 320 px viewport and 200% CSS zoom. Manual assistive technology checks pending. | CG-11 · Combined regression suite |
| CG-11 | Complete | Browser specs and support, API and worker tests, [test cases](../testing/e2e-test-cases.md) | 47 Python tests, 63 web tests, typecheck and build passed. Chrome passed 58/59 initially. UP-10 passed three retries after the test fix. | Local storage, simulated capacities, saved outputs for the review check. | CG-12 · Review the evidence |
| CG-12 | Complete | [Indoor pilot readiness](../testing/indoor-pilot-readiness.md) | Reviewed evidence from CG-01 through CG-11, links, remaining validation and rollback steps. | Supervised recording review only. Online deployment and operational approval remain pending. | End of queue |

### CG-10 and CG-11 verification

Two agents prepared the accessibility changes and independent workflow cases
in separate files. The combined run used both sets of changes. The release
review depends on verification of the integrated application.

**Accessible alerts.** Live messages include the recording, zone, tier and
video time. Keyboard focus is visible on scrollable zone tables and replay
controls. The live log adds a new escalation once across repeated polls.
Text persists when audio startup fails. The latest batch is retained even
when more than eight zones escalate together. The monitor and replay keep
sound opt-in. [AX-01 and AX-02](../../tests/e2e/specs/crowdguard-ui.spec.ts)
check the accessible DOM in Chrome, including a narrow screen and CSS zoom.
Screen-reader speech, OS scaling and physical speaker output need manual checks.

**Regression checks.** Ran the Web commands above and the following Python suite.

```powershell
.venv/Scripts/python.exe -m pytest -q --tb=short -rs apps/api/tests/test_analyses_api.py apps/worker/tests/test_analyze.py apps/api/tests/test_uploads_api.py apps/api/tests/test_monitor.py
```

All 47 Python and 63 web tests passed with zero skips. Python emitted one
Starlette TestClient deprecation warning. Five import rules held and the
generated client was current. The full Playwright suite used local Vite,
Chrome, generated media and intercepted storage. Both [WF cases](../../tests/e2e/specs/workflow.spec.ts)
passed, including resume, isolation, failure recovery and cleanup. The worker
tests checked empty scratch storage and the browser harness checked unfinished
multipart sessions. The initial result was 58 passed, one timeout and zero
skips. UP-10 exceeded the ten-second wait for the zone editor. A separate
wait for successful transfer of the retried part now precedes the editor and
preview checks. The same retry-count assertions passed three consecutive
runs with `--grep UP-10 --repeat-each 3`. Only UP-10 was rerun after this change.

**Real video exercise.** Chrome uploaded Studio in one PUT and Hall in five
parts with an 8 MiB test threshold and part size. Local storage verified
checksums. Both validation previews loaded. The harness submitted the original
zone configurations through FastAPI. Two workers used the existing indoor
detector. The dashboard showed both feeds and seven zone events. Both workers
had leases and previews together on 66 polls and finished on their first attempt.

| Recording | Annotated frames | Zone windows | Events matching clip manifests |
|---|---:|---:|---:|
| Studio | 240 | 40 | 3 |
| Hall | 331 | 44 | 4 |

Worker launch through exit took 216.11 seconds under concurrent test load.
Upload, validation and review were outside that interval. The original zones
lack documented limits. Capacity scenarios used fixtures.

**Review replay.** The initial session recorded processing and live events
before interruption. A separate Chrome check reopened the saved Studio and
Hall outputs using temporary database copies, FastAPI and local storage.
The harness mapped browser analysis IDs to archive IDs. For each recording,
Chrome sought to a timeline event, decoded video, saved a review, checked
handoff text and downloaded a ZIP identical to the saved archive. After reload,
selecting the same incident by ID restored its note. Pending incidents sort
first. The temporary database copies were removed. AWS delivery remains untested.

### CG-08 and CG-09 verification

Before starting an analysis, **Zone setup** lists the measured area, documented
limit and expected direction for each saved polygon. A missing input leaves
the associated output unavailable. Counts alone are enough to start.
The editor cannot verify the accuracy of measurements or venue approval.

Open **Recording timeline** under the annotated video. Filter by zone or
event type to pause at the first matching measurement. Each event shows the
window end time and seeks to the last frame inside that window. A forecast
has its own outcome and never assigns a severity. A missed crossing means
the tracked count reached the configured limit without an advance warning.

**Parallel local check.** Verified both original file hashes and saved zone
configuration hashes. Ran the web validation and readiness helpers on the
original polygons, then ran two analysis workers against an isolated queue
and local object store using the existing indoor detector. Both jobs finished
on the first attempt in 186.75 seconds combined. The monitor observed both
live together in 100 samples. Other local tests ran concurrently, so this
timing is for workflow verification only.

| Recording | Zones with area / limit / direction | Annotated frames | Zone windows | Recorded escalations |
|---|---|---|---|---|
| Studio | 4 / 0 / 0 | 240 | 40 | 2 High and 1 Caution |
| Hall | 4 / 0 / 0 | 331 | 44 | 4 Caution |

The web timeline ran on both fresh results. All seven events matched the
live snapshots and exported incident manifests by zone, time and level.
All occurred at the first one-second window end. No capacity events appeared.
One result run per analysis remained before cleanup. The test queue and
worker scratch directories were empty. This checks consistency across outputs.
No independent ground truth was available to score severity accuracy.

**Browser and unit checks.** Ran the Web commands above and the Chrome
suite with `--grep "ZQ-|TL-|IR-|CP-"` against local Vite, a fake API and
generated media. Typecheck, 63 unit tests, production build and all 12 selected
browser cases passed. The cases cover keyboard drawing, invalid sources,
mixed and complete inputs, simultaneous escalations, forecast outcomes,
missed crossings, review drafts, older recordings and a short clip. A
mid-review link renewal initially reset playback to zero. TL-04 now verifies
the selected time survives renewal and a forecast alone creates no incident.
The browser used simulated storage and capacity data. No live AWS requests
or production queue changes were needed.

### CG-07 verification

Open **View processing details** after a delayed update, or use `#monitor`
with a selected analysis. **Refresh status** checks the existing job and
worker health without submitting another analysis. The page distinguishes
queue wait, offline heartbeat, missing validation or analysis capability,
no recent progress, live progress, failed reads and completion. It clears
the five-minute stale notice on a fresh update. An offline report means
there was no recent heartbeat for the owner. It does not identify a failed
storage request or prove that a particular job has a worker.

The workflow page reads the typed runtime response while an active job
is displayed. This adds a read every five seconds alongside the existing
app-level notice poll. The app shell, API, retry policy and worker code
were left unchanged. Worker recovery requires an available worker, an
expired lease and a remaining attempt. A page refresh does not restart a
worker or force a retry.

```powershell
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
$env:CROWDGUARD_E2E_VIDEO = "off"
npm.cmd --prefix tests/e2e test -- --grep WH-
```

All 59 unit tests and all four selected Chrome cases passed, with no
skips. WH-01 exercised repeated refresh, queue readiness and completion.
WH-02 checked validation recovery. WH-03 distinguished runtime outage,
analysis outage, offline and fresh processing. WH-04 tested initial
connection failure and reconnect at 375 px. The test preview server was
stopped manually after assertions to finish teardown. Playwright exited 0.

The separate local queue exercise verified the original Studio and Hall
file checksums and eight zone definitions. It used two worker processes,
an isolated SQLite database, local storage and the CG-05 DirectML settings.
With the worker registry initially offline, both jobs were queued. The
harness claimed Studio, marked it processing and let a short lease expire
before starting the workers. The first harness run stopped on an incorrect
Windows path assertion. The repeat checked the exact abandoned run prefix.

| Recording | Successful attempt | Decoded frames | Zone windows | Live events matched to final clip |
|---|---:|---:|---:|---:|
| Studio | 2 | 240 | 40 | 3 |
| Hall | 1 | 331 | 44 | 4 |

Both jobs had active leases and live snapshots simultaneously in 65
samples taken about 0.5 seconds apart. Worker launch through exit took
114.95 s. Each analysis published one run. No claimable work, live jobs
or worker temporary files remained. The browser tests used generated
fixtures separately. This was a simulated interruption before inference,
without a production worker shutdown, cloud transfer or real notification.

### CG-02 verification

The built dashboard played the Studio and Hall annotated recordings in parallel in local Chrome. The original runs showed no invented capacity events. Both simulations used the existing hypothetical limits. All six event links selected the expected zone and source frame. The briefs included the same explanations as the dashboard.

| Recording and zone | Video time | Recorded evidence |
|---|---|---|
| Studio, `lower-right` | 5 s and 9 s | The count stayed at 19 before reaching 20 on both occasions. |
| Hall, `sample-4` and `sample-1` | 3 s and 4 s | Neither zone had four readings before the crossing. |
| Hall, `sample-1` | 8 s | The count fell from 62 to 54, then reached 61 against a limit of 60. |
| Hall, `sample-2` | Warning at 5 s, crossing at 7 s | The 1.71 s estimate was about 0.3 s early. The warning gave 2 s of video lead time. |

The checks used `npm.cmd --prefix apps/web run typecheck`, `npm.cmd --prefix apps/web test`, `npm.cmd --prefix apps/web run build` and `npm.cmd --prefix tests/e2e test -- --grep CP-`. The offline comparison checked zone, event timestamp, outcome and lead time against CG-01. These measurements describe tracked counts in recorded video, not wall-clock alert latency.
