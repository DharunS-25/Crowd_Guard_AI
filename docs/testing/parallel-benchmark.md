# CG-05 · Two-video processing benchmark

The [local profiler](../../scripts/benchmark_parallel.py) compares the same
two full recordings sequentially and in two spawned processes. It runs
the worker's `run_analysis` with live preview callbacks, the indoor detector,
ByteTrack, feature windows, policy, overlay, incident clips, manifests and
artifact registration. It creates temporary SQLite databases and local
object stores. It never starts a queue consumer or loads cloud settings.

## Reproduce

Use authorized local recordings and the existing checksum-verified indoor
ONNX model. Each zone file must be a UTF-8
[ZoneConfigCreate](../../packages/contracts/crowdguard_contracts/analysis.py)
object with the original ordered polygons, camera, measurements and sources.
Use matching input order. Keep these files private and out of version control.
Set the four PowerShell variables to the local paths before running.

```powershell
.venv/Scripts/python.exe -m pytest tests/core/test_parallel_benchmark.py -q --tb=short -rs

$settings = @($studioVideo, $hallVideo, '--zones', $studioZones, $hallZones,
    '--weights', 'var/models/yolov11_phd_s.onnx', '--backend', 'directml',
    '--device', '1', '--threads', '4', '--confidence', '0.25')
.venv/Scripts/python.exe scripts/benchmark_parallel.py @settings --output var/cg05-run1.json
.venv/Scripts/python.exe scripts/benchmark_parallel.py @settings --parallel-first --output var/cg05-run2.json
```

The adapter index is machine-specific. Check the worker configuration and
confirm which driver loads before running. DirectML requires an explicit
index. The initial device 0 attempt on this laptop loaded Intel graphics,
so it was stopped and excluded. Device 1 loaded the NVIDIA driver.

Use new report filenames for each trial. The CLI refuses overwrites. Run
the commands separately with no competing analysis jobs. The alternate order
checks for order effects. Keep hardware, software, zones and settings fixed.
Selecting `opencv` changes the backend and requires a separate comparison.

## Timing boundaries

- **Analysis wall time** starts after detector initialization, probe and
  any pair barrier. It ends on return from the worker. Sequential time is
  the sum of both calls. Parallel time is their union. The overlap is the
  intersection of their intervals on the system performance clock. Vision
  overlap measures just the two first passes. Parallel runs fail if these
  passes do not overlap. Throughput is total processed frames divided by
  analysis wall time. Real-time factor is total source seconds divided by
  that same time. Individual job times show how long each recording takes.
- **Cold wall time** includes process creation, imports, input probes,
  database setup, model loading, analysis, measurement digests and process
  shutdown. Each input gets a fresh detector and tracker in both modes.
  Post-run decoding for verification and parent cleanup are outside both
  clocks. A long-running worker may reuse its network.
- **Worker stages** partition analysis time at the worker's stage changes.
  The first pass includes decode, detection, tracking, zone measurements
  and live snapshots. The worker's `features` stage retrieves already
  computed windows. The `render` stage prepares the overlay manifest.
  The `encode` stage includes the second decode, drawing, H.264, incident
  packaging, result serialization and checksums.
- **Nested timings** are wall time in calls, including waits. OpenCV read
  measures time retrieving decoded frames. Detection includes crop setup,
  network calls and postprocessing. DirectML network time includes data
  transfers and synchronization. It cannot measure pure GPU kernel time.
  Tracking includes conversion and ByteTrack. Prefetch allows inference
  and tracking to overlap. Do not add these durations to stage totals.
- **Output timings** separate overlay reads, drawing, main FFmpeg send and
  close, and the incident callback including clip writing and ZIP insertion.
  FFmpeg can work asynchronously. Archive setup and finalization remain
  in the combined encode stage. Local publication includes file copies,
  metadata hashing and registration. No remote transfer was measured.
  Null means unavailable. Preview callbacks run in memory. There is no
  browser clock, so assessment-to-display latency remains unknown.

## Results · Studio and Hall, 19 December 2026

**Two workers saved 34.83 seconds per pair on average.** Analysis took
28.8% less time and throughput rose 40.5%. Parallelism lets Studio finish
while Hall is still running. Studio itself took 33.81 s on average in
parallel versus 32.52 s alone. These recordings contain 21.03 s of video
in total. Even together the two workers achieved only 0.245× real time.

Windows, RTX 2050, DirectML device 1, ONNX Runtime 1.24.4, four OpenCV
threads per worker, confidence 0.25. Detector version
`indoor-person-v1-directml@3f0a061b37f1398be76fc344c116a8a6c42fb835583cabe33ddd80812ef4af10`.
Verified original source checksums against the previous paired run. Read
the two existing zone snapshots from the prior isolated replay in immutable
read-only mode. Verified the revisions against saved results and used temporary
JSON exports. Four zones each, unchanged limits and one-second windows.
Both modes ran the same two 640-pixel crops per frame, 1,142 network calls
per pair. These are local processing times. Queue wait, S3 and browser
delivery can change application latency.

| Order | Sequential | Parallel | Speedup | Job overlap | Vision overlap | Cold sequential | Cold parallel |
|---|---:|---:|---:|---:|---:|---:|---:|
| Sequential first | 120.32 s | 83.29 s | 1.445× | 31.44 s | 21.69 s | 172.38 s | 102.78 s |
| Parallel first | 121.14 s | 88.52 s | 1.369× | 36.17 s | 24.13 s | 174.91 s | 107.00 s |
| Mean | 120.73 s | 85.90 s | 1.405× | 33.81 s | 22.91 s | 173.65 s | 104.89 s |

Pooled throughput was 4.73 versus 6.65 frames/s. Mean speedup above is
the ratio of mean times. Two trials show the observed range on this machine,
with no claim of statistical significance. Startup, cache state, system
load and GPU contention can change the result.

### Where time went

Mean seconds per job. Indented components below are nested measurements.

| Stage or timed call | Studio sequential | Studio parallel | Hall sequential | Hall parallel |
|---|---:|---:|---:|---:|
| **Whole job** | **32.52** | **33.81** | **88.21** | **85.90** |
| First pass | 24.60 | 22.95 | 49.78 | 50.99 |
| ↳ OpenCV frame reads | 1.14 | 0.82 | 4.02 | 3.39 |
| ↳ Detection including network | 22.22 | 21.15 | 42.59 | 43.85 |
| ↳ Network alone | 14.92 | 15.47 | 23.77 | 25.42 |
| ↳ Tracking with box conversion | 4.21 | 3.07 | 21.17 | 23.46 |
| Second pass and output preparation | 7.14 | 10.31 | 37.61 | 34.11 |
| ↳ Overlay frame reads | 1.58 | 2.28 | 4.58 | 4.83 |
| ↳ Overlay drawing | 3.44 | 4.62 | 24.64 | 21.25 |
| ↳ Main encoder send and close | 0.55 | 0.59 | 1.62 | 1.56 |
| ↳ Incident frame callback | 0.55 | 0.84 | 2.02 | 2.13 |
| Local publication and registration | 0.43 | 0.27 | 0.48 | 0.40 |

1. **Hall determined pair completion in both trials.** Its first pass
   consumed 59% of parallel wall time. About 18.43 s of the detection
   calls fell outside network execution. Profile crop preparation, filtering
   and merging separately before selecting an optimization. Tracking
   overlaps detection, so reducing tracker time alone may have limited impact.
2. **Drawing accounted for 62% of Hall's second pass.** The FFmpeg send
   and close calls were much shorter. For CG-06, one experiment within
   the existing worker scope is to overlap the second decode with rendering
   using a bounded buffer. Verify frame order, cancellation, memory and
   output parity before keeping any change. The read timing bounds the
   potential saving from hiding reads alone.
3. **Local artifact publication took under half a second per job.** No
   inference about network publication, browser latency or alert delivery
   follows from that number.

### Verification

- Four [generated-media tests](../../tests/core/test_parallel_benchmark.py)
  passed with no skips. These cover two independent stateful detectors,
  concurrent first passes, complete output decoding, cleanup on success
  and injected failure, duplicate path rejection and explicit adapter selection.
- In every mode Studio decoded 240/240 frames at 24 fps and produced 40
  zone windows. Hall decoded 331/331 at 30 fps and produced 44. The output
  verifier decoded both annotated MP4s and one incident clip per input
  against the archive frame spans on every pass.
- Each recording produced identical track and measurement digests across
  all four passes. Compared fields include track IDs, boxes and motion,
  zone features, quality, risk level and capacity outlook. Clip counts
  matched. This check does not compare encoded bytes or certify accuracy.
  Preview callback totals varied with wall time. No live alerts were sent.

## CG-06 · Faster overlay drawing

**Keep the renderer change.** The two final parallel trials saved 6.37 s
per pair on average against the two CG-05 parallel trials. Both finished
faster than the fastest CG-05 trial. The same Studio and Hall recordings,
source checksums, original zones, model, NVIDIA adapter, four-thread
budget and worker settings were used throughout. No sampling, resizing,
threshold, tracking, risk policy or encoding changes were introduced.

| Parallel metric | CG-05 mean | CG-06 trial 1 | CG-06 trial 2 | CG-06 mean |
|---|---:|---:|---:|---:|
| Pair analysis wall time | 85.90 s | 78.49 s | 80.58 s | 79.54 s |
| Frames per second | 6.65 | 7.27 | 7.09 | 7.18 |
| First-pass overlap | 22.91 s | 23.14 s | 22.60 s | 22.87 s |
| Studio overlay draw | 4.62 s | 2.63 s | 3.09 s | 2.86 s |
| Hall overlay draw | 21.25 s | 14.68 s | 15.23 s | 14.95 s |
| Hall second pass and preparation | 34.11 s | 28.32 s | 28.61 s | 28.46 s |
| Hall first pass | 50.99 s | 49.58 s | 51.15 s | 50.37 s |

Analysis time fell 7.4%, throughput increased 8.0% and Hall drawing time
fell 29.6%. The remaining largest stage is Hall's first pass. The 21.03 s
of source video still take considerably longer than real time. The results
apply to this local pair. They exclude S3, queue wait and display latency.

### Change and alternatives

The [renderer](../../crowdguard/overlay.py) fills a packed BGR array with
OpenCV instead of broadcasting a NumPy color tuple across every zone.
It preserves the original weighted blend and mask order. For unknown
regions, a 256-entry per-channel lookup applies the same truncating
hatch transform. It reuses the color buffer after blending. A separate
blend destination avoids a one-channel rounding difference detected on
an odd-width test image. Frames are still rendered in order with the
existing control checks and no additional queue or per-video frame cache.

- An earlier two-thread drawing experiment took 85.89 and 122.54 s.
  It did not reliably improve on CG-05 and was removed.
- The first direct-fill prototype took 83.55 s. The final version reuses
  the color buffer for unknown regions. Only the two final runs above
  contribute to the CG-06 mean.
- A fresh pre-change run took 144.67 s, including 75.71 s in the untouched
  Hall first pass. It provided the decoded reference for pixel checks.
  The speed comparison uses the original repeated CG-05 measurements
  requested here. The slower reference illustrates system variability.
  Two final runs do not establish performance on other hardware or venues.

### Output verification

CG-05's [profiler](../../scripts/benchmark_parallel.py) ran its parallel
mode with full verification. Both final runs and the pre-change reference
matched both CG-05 track and result digests. The digests cover all 571
frames of tracks, 84 zone windows, end counts, quality, levels and capacity
outlooks. No capacity limit was configured, so there were no positive
capacity forecasts to compare. All seven risk escalation records matched
the saved event payloads, including zone, level and time. Studio had three
and Hall four, all at video second 1. These are event timestamps, not
wall-clock notification measurements.

After the timed section, a local verification callback fully decoded each
annotated MP4 and each archived clip with OpenCV. It compared SHA-256 of
the ordered BGR frame data, clip frame ranges and event records against
the fresh pre-change run. Both final trials matched every decoded pixel.
Studio retained 240 frames and incident range `[0,144)`. Hall retained
331 frames and `[0,180)`. All temporary footage was discarded. This
establishes output parity on the recordings. No new ground-truth count
or safety accuracy was measured.

### Reproduction and checks

Run the two commands under [Reproduce](#reproduce) with new report names
and compare the `parallel` objects. For the parallel-only trials here, the
same verified input paths and private zone exports were passed to the
profiler directly. This PowerShell equivalent skips the sequential run.
The optional decoded digest comparison above was performed separately
inside the profiler's temporary-directory lifetime.

```powershell
$env:PYTHONPATH = ".;packages/contracts;packages/platform;apps/api;apps/worker"
@'
import json, sys
from pathlib import Path
from scripts.benchmark_parallel import Clip, Indoor, _mode
clips = [Clip(Path(v), json.loads(Path(z).read_text(encoding="utf-8-sig")))
         for v, z in zip(sys.argv[1:3], sys.argv[3:5])]
detector = Indoor(Path("var/models/yolov11_phd_s.onnx").resolve(), "directml", .25, 1, 4)
print(json.dumps(_mode(clips, detector, None, parallel=True), indent=2))
'@ | .venv/Scripts/python.exe - $studioVideo $hallVideo $studioZones $hallZones

.venv/Scripts/python.exe -m pytest apps/worker/tests/test_performance.py apps/worker/tests/test_analyze.py tests/core/test_indoor_detection.py tests/core/test_overlay.py tests/core/test_parallel_benchmark.py tests/core/test_import_boundaries.py tests/core/test_cli_compat.py tests/core/test_processing_service.py -q --tb=short -rs
.venv/Scripts/lint-imports.exe
.venv/Scripts/python.exe packages/api-client/generate.py --check
git diff --check
```

55 tests passed, zero skipped. All five import rules held. Generated client
current. Diff whitespace check passed with line-ending warnings. Coverage
includes cancellation after three rendered frames with no publication,
buffer reuse, frame release, palette parity, live escalation times, temp
limits, CLI compatibility and two-worker cleanup.

A separate 1,160 × 540 BGR region check alternated original and optimized
drawing order in ten paired batches of ten fills. The new code won all ten
batches for both colors. Median time per fill fell from 10.99 to 3.83 ms
for High and from 38.05 to 5.76 ms for unknown. Python-traced peak
allocations were about 3.76 MB for High in both versions and fell from
5.50 to 3.78 MB for unknown. These are local scratch measurements, not
whole-process or GPU memory limits.
