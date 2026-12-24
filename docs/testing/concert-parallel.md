# Parallel concert comparison

## What this measures

Two authorized simulated concert recordings share a fixed viewpoint. The
24 s clip is the 56–80 s extract of the 120 s recording. Each is 1600 × 900
at 12 fps. They overlap, so these observations cannot demonstrate accuracy
at another event. This is an experimental engineering check for recorded
footage. There are no independent safety labels or approved venue limits.

The local harness used isolated SQLite queues and filesystem object storage,
FastAPI, real worker claims, the existing indoor ONNX detector on DirectML
device 1, ByteTrack, a production React build and headless Chrome. It seeded
the completed local transfer, verified SHA-256, decoded the original video,
generated fresh camera checks and layout proposals, and started both jobs
from the dashboard. The baseline used the previous worker and dashboard
snapshots. Each recording retained its original four polygons and simulated
floor areas. The two side clusters have no reference measurements.
Video files, fingerprints, test databases and browser traces remain local.
No AWS upload or network transfer is timed.

## Timing and processing

Time from dashboard submission to completion includes admission, processing,
rendering and local artifact registration. Worker stage timing excludes
queueing. The two wall times overlap, so do not add them.

| Measurement | Local baseline | Final parallel run |
|---|---:|---:|
| Short decode, detection and tracking | 154.53 s | 81.94 s |
| Full decode, detection and tracking | 468.59 s | 289.77 s |
| Short encode | 44.00 s | 48.95 s |
| Full encode | 119.38 s | 106.56 s |
| Short submission to completion | 202.20 s | 137.25 s |
| Full submission to completion | 593.58 s | 399.02 s |
| Both complete from first submission | 593.58 s | 399.02 s |
| Paired GPU dispatches across both recordings | 0 | 105 |
| Exact reused crops | Disabled | 0 |

Both videos finished 194.56 s sooner (32.8% less elapsed time). The
second analysis began detection about 4.8 s after submission. Both
trackers were active for the shorter detection stage. A paired dispatch
consumed one crop from each recording. The two logs describe the same 105
dispatches. Both clips had motion and no exact repeats. The duplicate-crop
optimization only helped the controlled static-input test. Both camera checks
returned seven samples, no flags and the original automatic polygons.
The existing synthetic measurements were kept on the four reviewed zones.
No cross-feed counting or camera calibration was performed.

Treat this as an observed comparison, not an isolated effect of batching.
CPU and memory pressure varied, with other tests running during the baseline.
The earlier S3 run on these files took 89.14 s and 295.66 s in detection,
respectively, much closer to the final result than this local control.
Use repeated alternating trials on an otherwise idle host before adopting
the optional flags. The longer recording still takes longer than its duration.

## Reference counts and label interpretation

For each frame, reconstruct the generator's animated ground contact points
including its per-person sway and perspective projection. Assign to the first
containing polygon using the pipeline's pixel rounding and boundary convention.
Compare each twelve-frame average with `people_count_avg`. Mean absolute
error is measured in people per zone-window. A person hidden by another
person still contributes to the simulation count.

Divide reference count by the same simulated area to compare density bands
using [policy 0.2.0](../../crowdguard/risk/policies/crowdguard-default.yaml).
Caution starts at 2, High at 3.5 and Critical strictly above 5 people/m².
These checks do not validate those bands. No capacity values, learned severity
labels or unsourced escalation thresholds were introduced.

| Recording | Frames | Zone-windows | Count MAE, before and final | Reference band matches, before and final |
|---|---:|---:|---:|---:|
| Quick | 288 | 96 | 8.03 | 68 / 96 |
| Full | 1,440 | 480 | 5.09 | 400 / 480 |
| Combined, with overlap | 1,728 | 576 | 5.58 | 468 / 576 (81.25%) |

All 576 mean and end counts, densities and tiers matched the control.
The 14 alerts matched by recording, zone, level and video time. Motion
values were not bit-identical. Maximum absolute differences were 0.000035
px/s for mean speed, 0.000055 px/s for speed change and 0.00127 (px/s)²
for velocity variance. The current density policy does not use these values.

| Simulated density band | Reported Low | Caution | High | Critical |
|---|---:|---:|---:|---:|
| Low | 272 | 5 | 0 | 0 |
| Caution | 10 | 121 | 0 | 0 |
| High | 0 | 12 | 21 | 0 |
| Critical | 0 | 0 | 81 | 54 |

Only 40% of simulated Critical windows reached Critical. The other 81
were High. Stage Front was the largest error, averaging 24.36 people
undercounted on the short clip and 10.87 on the full one. This is a
detector limitation. Do not assume that preserving the old output
establishes safety or lower the policy thresholds to mask the error.

Each run produced matching live and saved zone counts and tiers, CSV
levels and overlay manifest levels. Chrome played both annotated results
at the requested timestamps. Both incident archives passed integrity
checks, both validations and analyses completed, and the worker temp
directory was empty.

## Alert measurement

The browser recorded worker emission timestamps, rendered notice timestamps,
Web Audio analyser peaks and native speech start, end and error events.
Timing starts at worker event emission, after video decoding and analysis.
An utterance starting does not prove it finished. A retry counts as delivered
only when the relevant zone and level complete. The original dashboard
sometimes grouped simultaneous alerts, so compare event coverage as well
as utterances. An analyser and local speech callbacks cannot prove that
someone heard the speaker.

| Browser measurement | Local baseline | Final parallel run |
|---|---:|---:|
| Worker alerts / matching notices | 14 / 14 | 14 / 14 |
| Completed event coverage | 14 / 14 | 14 / 14 |
| Speech starts / full utterances finished | 12 / 12 | 16 / 14 |
| Interrupted attempts followed by replay | 0 | 2 |
| Median visual delay | 188 ms | 351 ms |
| Median time to first speech attempt | 605 ms | 748 ms |
| Median start time of the successful utterance | 605 ms | 964 ms |
| Slowest successful start | 1.38 s | 16.25 s |
| Critical start, median / maximum | 683 ms / 1,383 ms | 518 ms / 1,269 ms |
| Confirmed double tones / scheduled batches | 12 / 12 | 11 / 12 |

The baseline used grouped utterances. Its start time is shared by all members
of a group, even when a particular zone name came later. The previously
saved S3 trial had two interrupted announcements, but the local control did
not reproduce those interruptions. Each final announcement identified the
correct feed, zone and tier. Full Exit Corridor Caution at 44 s was interrupted
twice. Its successful replay started 16.25 s after emission. Priority protects
urgent messages at the cost of slower delivery for queued messages. There
is no general two-second voice guarantee.

Three simultaneous events shared one buzz. Chrome scheduled 24 pulses in
the final run. The main-thread analyser missed both pulses for Full Stage
Front Caution at 33 s. A separate replay of that event on the built dashboard
confirmed two peaks of 0.174 and completed local speech. The original live
buzz remains unverified. Both the control and final runs showed a transient
monitor disconnect, followed by automatic recovery and all 14 notices.

## Repeating the comparison

1. Use the same authorized simulated MP4 files, pinned indoor weights, 0.25
   confidence, DirectML adapter and four reviewed polygons per clip. Start the
   dashboard with two job slots. Do not run two harnesses against the same queue.
2. For the control leave GPU batch size at 1, exact reuse off and additional-slot
   admission checks off. For the candidate set `CROWDGUARD_GPU_BATCH_SIZE=2`,
   `CROWDGUARD_ADAPTIVE_SAMPLING=1` and `CROWDGUARD_RESOURCE_SCHEDULING=1`.
   Reload workers for each condition. Use a separate database and file store
   for each one. In this check the worker used a 150 ms polling interval.
3. Check the fresh polygons against the saved references. Open the full
   recording's camera map over the short preview, discard the preview and
   keep the short clip's original outlines. Save the full map at analysis
   start. Both camera checks should use seven samples without unexpected flags.
4. Enable sound and speech in the monitor. Submit the long and short clips
   together. Record the first submission, terminal states, successful worker
   stage durations, actual overlap, paired call counter and reused crop count.
   A queued job alone is insufficient evidence of parallel inference.
5. Verify the annotated players at 16 and 74 s. Join each recorded live
   reading to the final API window, risk CSV and overlay manifest using
   recording, zone and window. Check feed identity, event level, video time,
   emitted timestamp, visual notice, tone onset and speech completion.
   Verify incident ZIP integrity and require no leftover worker temp files.

### First paired trial

The initial setup held back the second analysis for about 101 s under CPU
and RAM pressure, then resumed without operator input. Both trackers shared
78 paired calls. Overall time was 465.7 s. All 576 counts and tiers matched
the baseline. Reading filenames took roughly six seconds per utterance.
Four interrupted messages replayed. The last successful utterance for a
queued Caution started 39.17 s after emission. This motivated shorter spoken
feed numbers and a separate RAM budget for a companion sharing the model.
A loopback reset was logged during the full-video seek. The browser then
played the requested segment and both recordings reached the completed state.

## Checks

The following commands run from the repository root. Keep GPU runs separate
from deterministic CI. The browser cases use generated media, controlled API
responses and simulated speech. The concert runs used the actual worker
and the local Microsoft David voice.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/core/test_indoor_detection.py tests/core/test_processing_service.py apps/worker/tests/test_admission.py apps/worker/tests/test_runner.py apps/worker/tests/test_analyze.py apps/worker/tests/test_detector_config.py tests/core/test_camera_quality.py apps/worker/tests/test_validate_upload.py packages/platform/tests/test_repositories.py apps/api/tests/test_analyses_api.py apps/worker/tests/test_performance.py
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web test
npm.cmd --prefix apps/web run build
$env:PYTHONPATH = ".;packages/contracts;packages/platform;apps/api;apps/worker"
.venv/Scripts/python.exe packages/api-client/generate.py --check
.venv/Scripts/lint-imports.exe
git diff --check
```

The final combined Python run passed 99 tests with one Starlette test-client
deprecation warning.
Web typecheck, all 68 web tests, the production build, generated API check,
five import contracts and whitespace checks passed. The eight Playwright
cases selected by `CG-17/27|CG-18|WF-01|Z[QA]-` passed with an in-process
Vite server on port 4183. Earlier standalone Windows test wrappers stalled
in teardown. The combined runner exited cleanly.
