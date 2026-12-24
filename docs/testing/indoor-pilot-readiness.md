# CrowdGuard AI indoor pilot readiness

**Decision — proceed with supervised review of authorized recordings on a trusted network. Hold operational use and public release.** Operators can inspect recorded video, check zone measurements and document discrepancies. Keep admission, crowd control and emergency decisions with the venue team under its existing procedures. The evidence covers uploaded recordings, and the monitor follows worker progress in video time. [Scope and deployment boundary](../architecture/system-architecture.md) · [Evaluation protocol](indoor-capacity-validation.md)

## What operators can verify

| Work | Evidence | Pilot implication |
|---|---|---|
| CG-05 and CG-06 · Processing | The two-recording benchmark averaged 120.73 s sequentially and 85.90 s in parallel. Overlay optimization reduced the parallel mean to 79.54 s. Comparisons covered 571 frames, 84 zone windows, seven escalations and two clips. [Benchmark and timing boundaries](parallel-benchmark.md) | The timings exclude browser transfer and queue wait. Measure local performance on the intended hardware. |
| CG-07 · Recovery | In an isolated two-worker queue, one expired lease required a second attempt. Each recording published one result run. [Recovery exercise](../prompts/FEATURES.md#cg-07-verification) | Check the worker heartbeat, stage and lease before resubmitting. Refresh reads the current job. |
| CG-08 and CG-09 · Zone review | All eight zones had an area. All lacked a capacity and direction. The timeline matched seven events in the live snapshots and clip manifests, all at the first window end. [Zone and timeline checks](../prompts/FEATURES.md#cg-08-and-cg-09-verification) | Verify the area source and polygon against the actual floor plan. Review early events against the footage. Agreement across outputs measures consistency. |
| CG-10 · Accessibility | Chrome checks covered keyboard replay, visible focus, a 320 px viewport, 200% CSS zoom, blocked audio and repeated polling. [Accessibility checks](../prompts/FEATURES.md#cg-10-and-cg-11-verification) | Test screen-reader speech, device scaling, audio and voice delivery on the operator workstation. |
| CG-11 · Workflow | The two-recording cases exercise resumed uploads, both zone modes, playback, notes, handoff, owner isolation, failure recovery and cancellation. [Fixture boundaries](e2e-test-cases.md#9-cg-11-two-recording-workflow-regression) · [Integrated results](../prompts/FEATURES.md#cg-10-and-cg-11-verification) | Confirm the storage and worker paths exercised in each run. The Chrome fixtures simulate capacity and storage responses. |

## Forecast and severity evidence

**Keep the short-history candidate offline.** The original Studio and Hall recordings lacked documented limits, so real crossing coverage is undefined. With simulated limits, CG-01 warned before one of six crossings with two seconds of video lead time. CG-02 reproduced the zone and timing for each simulated event. [Baseline](capacity-benchmark.md) · [Replay explanations](../prompts/FEATURES.md#cg-02-verification)

CG-03 warned before two of six simulated crossings and produced four false warnings. Correct decisions fell from 33 of 44 to 31 of 44. In the CG-04 archive replay, both methods missed all nine simulated crossings and CG-03 produced 17 false warnings. Reference counts came from tracks. The study still needs independent annotations and approved limits. [Candidate comparison](capacity-candidates.md) · [Archive replay](indoor-capacity-validation.md#archive-replay)

The dashboard displays experimental density tiers. A forecast, a missed crossing and a severity escalation have distinct meanings. Preserve `INSUFFICIENT_DATA` when evidence is inadequate. The two recordings do not establish four-tier accuracy, crowd safety or a wall-clock alert guarantee. [Assessment rules and validation gates](../architecture/risk-assessment.md) · [Zone review evidence](../prompts/FEATURES.md#cg-08-and-cg-09-verification)

## Evidence required to expand use

| Owner | Evidence to collect before sign-off |
|---|---|
| Venue and data owners | Approve recording access, retention and deletion. Confirm each camera view, measured usable area, direction where applicable, documented zone limits and revisions. Define the operational meaning of all four tiers and how to handle unknowns. [Study setup](indoor-capacity-validation.md#freeze-the-study-before-opening-the-holdout) · [Open decisions](../architecture/risk-assessment.md) |
| Evaluation team | Freeze the evaluation plan before opening unseen venues and events. Obtain independent counts, adjudicated crossings and separately reviewed severity labels. Report per-tier precision and recall, confusion matrix, macro-F1, missed High and Critical cases, unknown rates, calibration, warning coverage, false alarms and lead times. Agree acceptance criteria with the venue owner before scoring. [Independent annotation and scoring](indoor-capacity-validation.md) · [Severity validation](../architecture/risk-assessment.md) |
| Operations and accessibility leads | Rehearse worker loss, reconnect, stale readings, silent fallback and recovery on target devices. Measure end-to-end notification delay under representative load. Record operator review and written approval. [Workflow cases](e2e-test-cases.md) · [Monitor behavior](../architecture/system-architecture.md) |
| Security and platform owners | Verify authenticated ownership, quotas, rate limits and audit records before public access. Exercise real sandbox storage permissions, CORS, checksum verification, expiry, multipart abort and deletion under the approved retention policy. [Deployment controls](../architecture/system-architecture.md) · [Storage verification](../architecture/s3-upload.md) |

## Stop and rollback

1. Before the exercise, record the last verified application build, compatible database schema, detector and policy versions, and zone configuration digests. Confirm a restorable backup under the approved retention rules. [Run and artifact contracts](../architecture/system-architecture.md)
2. If an alert goes stale, a review crosses recordings, or playback disagrees with a zone result, pause intake and tell operators to suspend use of affected outputs. Mute optional alerts. Capture the affected analysis and run IDs, window, versions and symptom in the restricted incident record. [Recovery and review](../prompts/FEATURES.md#cg-07-verification)
3. Let unaffected jobs drain. Cancel affected jobs through the application, check lease expiry and verify cleanup of temporary files and incomplete uploads. Preserve registered evidence under its retention policy. Restore the verified application, worker, detector and policy set together. Check schema compatibility before reusing the database. [Cancellation and cleanup cases](e2e-test-cases.md) · [Storage lifecycle](../architecture/s3-upload.md)
4. Confirm API health and worker readiness, then repeat the two-recording regression, review access checks and verify timeline, clip and note isolation. Resume supervised review only after the operator records the result and approves resumption. The rollback procedure still needs an on-site rehearsal. [Regression scenarios](e2e-test-cases.md#9-cg-11-two-recording-workflow-regression)
