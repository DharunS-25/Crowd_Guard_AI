# Indoor video benchmark · 18 December 2026

## Scope

Windows, RTX 2050, ONNX Runtime DirectML 1.24.4, device 1 on the test machine.
Both passes used the same pinned indoor person model, original files,
zone configuration IDs, 640-pixel model inputs and ByteTrack settings.
No frame sampling or quantization was introduced.

| Measurement | Studio, 240 frames at 24 fps | Hall, 331 frames at 30 fps |
|---|---:|---:|
| Previous CPU application job | 259.9 s | 534.0 s |
| GPU application job | 64.2 s | 248.8 s |
| CPU decode, detect and track | 230.1 s | 406.3 s |
| GPU decode, detect and track | 26.1 s | 84.3 s |
| Synchronized local GPU, sequential stages | 23.45 s | 70.43 s |
| Synchronized local GPU, one frame ahead | 29.45 s | 54.76 s |

Job durations start at queue entry and end at result registration. They
exclude initial upload and validation. The application jobs were submitted
together. The hall download lasted 87.8 seconds and the studio finished
before hall inference began. Their detection times are therefore not a
controlled GPU parallel throughput measurement. Two additional local
tests synchronized the start of both warmed workers, excluded all cloud,
rendering and dashboard work, and processed all 571 frames. Overlapping
GPU detection with ordered CPU tracking shortened the pair's completion
time by 22.2%. The studio took longer under contention. These are individual
runs and wall time varies with machine load and S3 transfer speeds.

## Output comparisons

Across 40 studio and 44 hall windows the GPU reproduced the CPU mean
counts, end counts and physical density values exactly in the application
and both local tests. The application reproduced all 84 tiers, seven
alert entries and two grouped browser alarms. No Critical windows occurred.
Maximum absolute change in mean speed was 0.000053 pixels/s and in
velocity variance 0.053 square pixels per square second. The comparison
does not certify identical trajectories, individual IDs or general accuracy.

Hall single-frame checks at frames 0, 165 and 330 matched the same 18,
20 and 20 manually marked subjects out of 20 per frame at IoU >= 0.5.
These are selected visible people, without a full false-positive audit.
The studio matched 10 of 12 manually checked zone totals. The hall used
illustrative 20 m² areas. The studio used floor markings. These tests
check processing consistency and do not validate physical safety.

## Offline temporal experiment

The GRU used 999,313 trainable weights, three consecutive one-second
windows, six features and a one-second forecast horizon. The two independent
fits used the opposite recording for evaluation. No GPU replays were added
as duplicate training data. Targets were detector-derived densities.
Neither recording has reviewed incident labels or a transition between tiers
within an individual zone. No Critical examples were present.

| Train → evaluate | Training / test sequences | GRU density MAE | Last-value MAE | GRU tier matches | Last-value matches |
|---|---:|---:|---:|---:|---:|
| Hall → studio | 32 / 28 | 0.1793 | 0.0290 | 28/28 | 28/28 |
| Studio → hall | 28 / 32 | 0.5266 | 0.1873 | 24/32 | 32/32 |

Errors are in people/m². The last-value baseline won on both recordings.
The experiment is ineligible for live decisions. Before considering
deployment, collect independent, calibrated indoor events with reviewed
outcomes across all four tiers, including transitions and difficult views.
Reserve entire events for validation and testing. Assess missed alerts,
false alerts and warning lead time on those events.
