# Dense zone comparison on the simulated indoor concert

The opt-in detector recovered 45 of the 46 Critical stage-front windows in
the full concert. The baseline missed all 46. This test evaluates agreement
with a simulated density policy. The footage provides no evidence of actual
danger or accuracy at another venue. Keep the feature off by default.

## Test setup

Compare the [previous paired run](concert-parallel.md) with a second run using
`CROWDGUARD_DENSE_DETECTION=1` on the worker. Both recordings ran concurrently
through local validation, automatic zone review, paired DirectML inference,
ByteTrack, experimental policy `crowdguard-default@0.2.0`, live monitoring,
output registration and Chrome replay. The test used isolated local storage.
Both candidate manifests recorded the same detector digest and
`+batch2+dense-v1`. The proposed and saved zone files for each clip matched
their baseline byte for byte, including simulated floor areas.

The 24 s clip is seconds 56–80 of the 120 s recording, cropped in time and
zoned separately. Both use 1600 × 900 video at 12 fps. Treat these as two
workloads on one scene. Development used nearby footage from this concert.
Reference counts use simulated ground contacts including occluded performers.
Compare mean counts for each one-second window in each of four zones.
Reference tiers use the same density boundaries as the experimental policy.

## Baseline → refinement

| Workload | Mean absolute error in people | Matching tiers | Critical true positives | Critical false positives | Critical misses |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full concert | 5.090 → 2.905 | 400 → 455 of 480 | 37 → 82 | 0 → 0 | 53 → 8 |
| Short clip | 8.030 → 3.659 | 68 → 92 of 96 | 17 → 41 | 0 → 0 | 28 → 4 |
| Full concert excluding seconds 56–80 | 4.415 → 2.728 | 330 → 361 of 384 | 15 → 36 | 0 → 0 | 27 → 6 |

Critical precision was 100% in both runs on this simulation. Recall rose from
41.1% to 91.1% on the full recording and from 37.8% to 91.1% on the excerpt.
Seven of the eight remaining full-concert misses were in the exit corridor.
Five Low ticket-queue windows were classified as Caution, including two
announcements at 20 s and 23 s. Both runs produced those two false alerts.
The selection rule favors more confident detections, so overcounts remain
possible. Independent indoor recordings with reviewed counts and risk labels
are needed before deployment.

## Processing and live alerts

| Elapsed seconds | Baseline | Refinement |
| --- | ---: | ---: |
| Both jobs complete from test start | 399.024 | 361.745 |
| Short job complete from test start | 137.311 | 144.455 |
| Full decode, detection and tracking | 289.766 | 280.625 |
| Short decode, detection and tracking | 81.937 | 101.469 |
| Full encode | 106.563 | 79.156 |
| Short encode | 48.953 | 39.875 |

The worker processed 1,665 extra views for the full recording and 569 for the
excerpt. The pair finished 9.3% sooner, with 27.4 s of the difference in full
video encoding. These are single runs on different days. Machine load and
GPU pairing varied. A detector speedup cannot be inferred.

| Browser metric | Baseline | Refinement |
| --- | ---: | ---: |
| Notices and completed zone/feed utterances | 14/14 | 14/14 |
| Interrupted attempts retried | 2 | 1 |
| Median notice delay | 351 ms | 190 ms |
| Median successful speech start | 964 ms | 603 ms |
| Longest successful speech start delay | 16.252 s | 9.670 s |
| Critical announcements | 3 | 5 |
| Median / slowest Critical start | 518 / 1,269 ms | 482 / 1,500 ms |

Delays start at worker event emission. They exclude video processing time.
Chrome reported speech completion for every event and the audio graph showed
24 of 24 tone pulses in the retest. This checks browser callbacks and signals,
not physical speaker volume. The baseline captured 22 of 24 pulses with a
shorter observation buffer. The retest reported two Windows connection resets
during replay setup. Both videos played, and all 576 live windows matched
the exported levels, CSV and overlay. Both incident archives passed integrity
checks and both validation and analysis jobs completed for each workload.

## Repeat the offline comparison

Use local harness exports with matching source videos, saved polygons, policy
and simulation reference. Keep recordings and generated results outside Git.

```powershell
.venv/Scripts/python.exe scripts/compare_dense_counts.py --truth var/cg-pair/truth.json --baseline var/cg-pair/final --candidate var/cg-pair/dense-retest --output var/cg-pair/accuracy.json
```

The report separates both clips, the matching source interval and the rest
of the full recording. It also breaks down error and tier matches by zone.
Speech and stage timings come from the browser trace and worker logs.
