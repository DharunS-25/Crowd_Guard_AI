# CG-04 · Independent indoor capacity evaluation

**Decision — keep CG-03 offline.** On four new research recordings, neither
forecast warned before any of nine simulated crossings. CG-01 matched a silent
baseline. CG-03 produced 17 false warnings. [Replay details](#archive-replay)
follow the protocol. The replay lacks approved limits and adjudicated counts,
so the independent validation gate remains open.

CG-04 defines how to evaluate the existing methods. It adds no predictor.
The [risk boundary](../architecture/risk-assessment.md#experimental-capacity-outlook-v1)
keeps these forecasts experimental and separate from severity, incident
selection and alarms. No policy, detector, training or deployment changed.

## Freeze the study before opening the holdout

1. **Permission and retention.** Record the custodian, documented authority
   for evaluation and annotation, allowed locations, approved reviewers,
   notice or consent requirements, and separate expiry dates for source,
   derived frames, labels, results and backups. Resolve D-11 and D-18 for
   this study before intake. Missing permission or expiry blocks use.
   Use encrypted, access-logged storage outside Git. Replace identities with
   study IDs, restrict the key separately and collect no face identifiers.
   On withdrawal or expiry revoke access, remove copies and derivatives,
   retire affected scores and log deletion or the backup expiry. Release
   aggregates only as authorized.
2. **Freeze the zone.** Save camera, image dimensions, orientation, ordered
   polygon vertices, config revision and digest, floor survey, units,
   measurement date and uncertainty. Record the applicable integer occupancy
   limit in people, zone scope, document reference, named owner, revision,
   effective interval and sign-off. Verify it matches this exact layout.
   Never derive a limit from pixel area, total attendance, observed peaks or
   a target score. Without one, count review may proceed but real crossing
   scores are undefined. Isolate any simulation in a separate report.
3. **Group before sampling.** Catalogue venue, event, session, camera,
   original recording, derivatives and content digests. Link repeated
   events, alternate views, overlapping clips, re-encodes and duplicates
   using manifests, frame similarity and human review. Keep connected
   groups together. Reserve entire unseen venues and events for final
   evaluation. Split the remainder into development and tuning by venue
   and event too. Quarantine uncertain provenance. Check for intersections
   with training, calibration and past evaluation sets before windowing.
   Exclude Studio, Hall, the [earlier study](indoor-temporal-study.md) and
   the four runs below from future blind testing.
4. **Lock the plan.** Sign and hash the split manifest, permissions, zone
   revisions, detector and tracker versions, scoring code, horizon, inclusion
   rules, sampling plan and decision criteria. Include stable periods, sudden
   rises, reversals, queues, occlusion, poor lighting and gaps. Sample full
   runs without selecting on outcomes. Fit any transforms on development
   groups only. Keep test labels sealed until predictions are frozen. Any
   change after unblinding needs a fresh holdout.

## Independent count annotation

Use unannotated video. Two reviewers independently count every scheduled
endpoint without predictions, thresholds, alerts or each other's labels.
Match presentation timestamps (PTS) in original display order, preserving
time base and origin. For each complete one-second window `[start,end)` use
its last presented frame strictly before end. Record both frame PTS and
decision time. Never rely on rounded frame numbers for variable-rate media.
Flag cuts, dropped frames, duplicate timestamps and timing disagreements.
Do not move a label to a clearer frame.

Use the visible ground contact midpoint between the feet, consistent with
the detector's bottom-center proxy. Include boundaries and assign shared
points to the first polygon in frozen order, as in [zone assignment](../../crowdguard/processing.py).
Log ambiguous boundary cases. Review adjacent frames only to resolve an
identity or occlusion at the target instant. Never feed that review into
a forecast. Record an exact zero only with a clear empty view. Otherwise
store a range and reason such as `occluded`, `boundary` or `timing`. A third
blinded reviewer adjudicates every count, timing or visibility disagreement
against the original frame. Preserve both originals, reviewer IDs, timestamp,
rationale and revision. Never average votes. Unresolved labels stay null,
break reference continuity and appear in the exclusion report. Report
pre-adjudication exact agreement and absolute differences.

### Example annotation

Synthetic exercise only. The study manifest would bind the identifiers
below to private permission, media and configuration records. The two
reviewers disagreed about a person on a shared edge. The first polygon
owns the boundary. No venue limit or severity is implied.

```json
{
  "study": "DEMONSTRATION", "venue": "V1", "event": "E1",
  "recording": "R1", "camera": "C1", "zone": "Z1", "zone_revision": 2,
  "window_index": 3, "start_s": 3, "end_s": 4, "frame_index_zero_based": 99,
  "pts": 99, "origin_pts": 0, "time_base": [1, 25],
  "reviews": [
    {"reviewer": "A", "count": 7, "reason": "clear"},
    {"reviewer": "B", "count": 6, "reason": "boundary"}
  ],
  "adjudication": {
    "reviewer": "C", "count": 7, "reason": "Z1 first on shared edge",
    "revision": 1, "reviewed_at": "2026-01-10T12:00:00Z"
  },
  "limit_people": null, "limit_source": null, "crossing_eligible": false
}
```

The label belongs to 3.96 s and the decision to 4 s. Frame 100 belongs
to the next window. If the foot position remains obscured, retain the
range 6–7, set the final count to null and exclude that endpoint. The
missing limit blocks a projection even with an exact count.

## Scoring and decision

- **Count performance.** Join at the frozen recording, camera, zone,
  revision and PTS. Compare the detector's end count to the adjudicated
  count. Report paired sample size, mean absolute error, bias (detected
  minus reference), undercount frequency and missing predictions by
  venue, crowd size and visibility. Keep missing readings out of error
  arithmetic and in coverage totals.
- **Forecast performance.** Run the [CG-01 baseline](capacity-benchmark.md),
  [CG-03 candidate and unchanged count](capacity-candidates.md) on identical
  causal detector inputs. Reset at analysis, attempt, recording, camera,
  zone, revision or limit changes and quality gaps. Keep the reference
  series independent. A reference crossing requires consecutive reliable
  counts below then at or above the limit. Initial above-limit readings
  earn no credit. Credit the earliest warning for the next crossing in
  `(issue, issue + 3 s]` once. Record duplicates, false warnings with full
  follow-up, and incomplete follow-up separately. Never bridge a gap.
  Include reference crossings during detector outages in the overall miss
  count with a reason. Also report paired results on common usable segments.
- **Decisions.** For each below-limit reference endpoint with three complete
  one-second follow-ups, predict whether any reaches the limit. Count warm-up
  silence as no warning. Tabulate TP, TN, FP, FN, accuracy and positive recall.
  Report unavailable detector inputs separately and alongside overall service
  misses. Report event coverage, misses, duplicate and incomplete totals,
  false warnings per usable zone-hour, and minimum, median and maximum lead
  in video seconds with sample sizes. Use null for zero denominators.
  Report both pooled and per-venue results. For paired uncertainty resample
  whole venues then events within venue, keeping the same runs for each
  method. Overlapping decisions are dependent.
- **Severity validation.** A crossing supplies no severity label. Keep
  missing or ineligible risk evidence as `INSUFFICIENT_DATA`. Follow
  [risk validation gates](../architecture/risk-assessment.md#9-validation-gates-before-any-status-above-experimental)
  separately with owner-defined classes, held-out severity labels,
  per-class metrics, high-risk misses, calibration where applicable,
  operator shadow review and written approval.

**Proposed advancement criteria, pending owner approval.** Before collection,
the owner and evaluator must sign the minimum venues, events, crossings and
exposure from a precision or power analysis, allowable count error and missing
coverage, absolute false-warning budget and useful lead time. Require all
data gates, plus a positive lower bound of the paired 95% interval for
coverage improvement over CG-01, an upper bound at or below zero for the
increase in false warnings per zone-hour, and no reduction in median lead
on jointly covered events. Require review of every missed crossing and
venue regression. Missing approvals, insufficient positives, undefined
comparisons or failed gates keep the candidate offline. Passing would
permit consideration for a separate shadow study only.

## Archive replay

**Exploratory simulation only.** Four different full recordings, two venues,
two event groups. These experiments are separate from Studio, Hall and
the prior Wuppertal entrance and Düsseldorf Messe crossing series. No
training, tuning or reuse as a future blind test. The archive trajectories
serve as both past inputs and future observations. They may include tracking
and smoothing errors. They lack the independent human review required above.
Camera synchronization and exact PTS alignment were not independently
certified. This replay measures the temporal rules alone. It cannot establish
detector accuracy, real capacity, severity or operator alert latency.

### Sources and handling

Forschungszentrum Jülich, [Pedestrian Dynamics Data Archive](https://doi.org/10.34735/ped.da).
The [archive paper](https://collective-dynamics.eu/index.php/cod/article/view/A28)
describes the video and trajectory data. Credit the original investigators
including A. Seyfried and M. Boltes.

- [Rotunde, Jülich, 7 December 2005](https://ped.fz-juelich.de/da/doku.php?id=bottleneck1)
  ([DOI](https://doi.org/10.34735/ped.2005.2)). Inside-bottleneck top view
  and corresponding TXT trajectories.
- [Bergische Kaserne, Düsseldorf, 30 November 2006](https://ped.fz-juelich.de/da/doku.php?id=bottleneck2)
  ([DOI](https://doi.org/10.34735/ped.2006.2)). Camera 1 and published combined
  two-camera trajectories. Acknowledge DFG grants KL 1873/1-1 and SE 1789/1-1.

Read publicly provided research files in memory for this comparison.
No footage or individual tracks saved to the repository or sent to a service.
The local analysis used ZIP member integrity checks and FFmpeg full decode
through a pipe with `-xerror -map 0:v:0 -fps_mode passthrough -f null -`.
All four decoded at 25 fps. The participant ID totals matched the archive
metadata. IDs identify tracks within a run only.

| Run | Video / TXT SHA-256 prefixes | Frames | Tracks | Usable endpoint seconds | Decisions | Crossings at second |
|---|---|---:|---:|---|---:|---|
| Rotunde 080_40 | `0e70c59beb84b2d9` / `d1f68663721c2fe3` | 778 | 40 | 2–30 | 26 | None |
| Rotunde 080_60 | `d0fd512bafd48a02` / `3f7ec90020bf1d99` | 1,232 | 60 | 2–48 | 44 | None |
| Caserne b090 | `709be9d877795153` / `fde4dcba384dabc3` | 2,942 | 170 | 4–116 | 12 | 5, 19, 24, 56, 103, 109 |
| Caserne b100 | `704ce6da1ab538ae` / `c78987786c47c6e1` | 2,911 | 178 | 12–113 | 6 | 13, 105, 108 |

### Reproduction and scoring

1. For each named WMV and matching TXT, use complete 25-frame blocks from
   frame zero, bounded by decoded length and last trajectory frame. Use
   the archive's coordinates and time columns. These study rectangles
   approximate the first two metres of the passage. Rotunde uses metres
   `0.2 ≤ x < 1.0, −1.1 ≤ y < 0.9` and frame `25 × seconds + frame`.
   Caserne uses centimetres `−w ≤ x < w, 0 ≤ y < 200` with half-width
   `w = 45` for b090 and `50` for b100.
2. Require an observation somewhere in the scene at each frame. For sparse
   Rotunde tracks allow a one-frame lookback, taking the latest observation
   per ID. For Caserne use the exact frame. At each endpoint count unique
   observed IDs inside the rectangle on the last frame under that same rule.
   A covered scene can have zero inside. Exclude incomplete windows. The
   291 retained zone-seconds include warm-up and at-limit time.
3. Use the **hypothetical four-person crossing** fixed before scoring for
   all runs. No sourced limit exists here. Use a separate history per run,
   no optional accumulation field, and only count differences. Replay
   [CapacityTracker.observe](../../crowdguard/capacity.py) and the
   [CG-03 comparison functions](../../scripts/compare_capacity_forecasts.py)
   in memory. Run `_variants`, `_score_decisions` and `Scores.score_events`
   once per contiguous series with the same window times. An independent
   arithmetic recount agreed on all three matrices and event totals.

| Method | TP / TN / FP / FN | Correct decisions | Covered | Missed | False | Incomplete | False / zone-hour |
|---|---|---:|---:|---:|---:|---:|---:|
| CG-01 capacity.v1 | 0 / 72 / 0 / 16 | 72/88 (81.8%) | 0/9 | 9 | 0 | 1 | 0 |
| CG-03 short_history.v1 | 0 / 55 / 17 / 16 | 55/88 (62.5%) | 0/9 | 9 | 17 | 1 | 210.31 |
| Unchanged | 0 / 72 / 0 / 16 | 72/88 (81.8%) | 0/9 | 9 | 0 | 0 | 0 |

No duplicates or credited warnings. Lead times are undefined for all three
(n = 0). The false rate extrapolates 17 warnings over only 291 zone-seconds.
Do not use it as an operational hourly estimate.

Rotunde contributed 70 negatives and no crossings. CG-03 gave 6 and 11
false warnings respectively, often after a rise from one to two. Both
rules warned at second 29 in 080_40 with insufficient follow-up. Caserne
contributed all 16 positive decisions and two negatives. Both rules saw
the first crossing in each run immediately after the first usable reading.
For every later crossing the below-limit readings were flat or falling
before the jump. Both rules require a rise. This explains how CG-01 matched
a silent baseline and still missed every event.

The earlier [Studio and Hall simulation](capacity-candidates.md) gave
CG-01 33/44 correct with 1/6 crossings covered and CG-03 31/44 with 2/6.
Different zones, input measurements and simulated limits prevent pooling
these scores or interpreting their difference as a change in model quality.
