# Capacity outlook v1 · indoor replay check

The live and final estimators use [the same experimental calculation](../architecture/risk-assessment.md#experimental-capacity-outlook-v1).
To enable it for an actual analysis, enter a whole-person limit and its
documented source, owner and revision for each relevant zone before analysis.
A floor area alone does not provide a capacity. Archived results without this
field do not acquire forecasts automatically.

## Parallel runs

Two independent worker processes ran the complete recordings with the indoor
DirectML detector. Source checksums and original zone configuration digests
matched the earlier indoor runs. Each worker used isolated local storage,
a fresh database and a separate tracking context. No S3 upload, live camera
or shared operational queue was involved. Times cover worker analysis from
source retrieval through output registration, excluding model initialization
and input validation.

| Recording | Frames | Zone windows | Original settings | Simulated limits | Hypothetical limit per zone |
| --- | ---: | ---: | ---: | ---: | ---: |
| Studio | 240 | 40 | 41.39 s | 41.51 s | 20 |
| Hall | 331 | 44 | 102.38 s | 127.30 s | 60 |

Processing overlapped for 41.39 s in the original pair and 41.51 s in the
simulated pair. These are individual observations under variable system load.
Both runs produced the expected annotated frame counts and readable incident
archives. All 84 live zone outlooks agreed with the final result windows in
each pair. The simulations left the risk tiers unchanged. The studio had
three severity escalation events and the hall had four in each pair.

## What the forecasts caught and missed

Neither original zone configuration had documented limits. All windows
correctly withheld capacity forecasts. A separate simulation used hypothetical
limits solely to exercise the feature. The limits have no venue approval.

Count a crossing when two successive usable readings change from below the
limit to at or above it. Exclude zones already at the limit on first observation.
A warning covers the next crossing within its own projection horizon.

| Simulation | Crossings | Predicted | Missed during warm-up | Other misses |
| --- | ---: | ---: | ---: | ---: |
| Studio | 2 | 0 | 0 | 2 |
| Hall | 4 | 1 | 2 | 1 |

The only warning came from hall zone `sample-2` at video second 5. Its four
tracked counts were 54, 56, 57 and 58. All six pairwise slopes were positive.
The estimate was 1.71 s until 60 people. At second 6 the count dropped to 56,
then reached 63 at second 7. The other crossings followed flat or falling
counts or arrived before four observations were available.

**One of six crossings had advance warning.** These short clips and selected
test limits cannot establish prediction accuracy. The comparison uses the
detector's own counts without independent labels. The warning is advisory,
and a missing warning cannot rule out congestion. Video seconds are separate
from wall-clock delivery time. Both analyses ran slower than playback.

## Repeatable checks without private video

- `.venv/Scripts/python.exe -X faulthandler -m pytest -q --tb=short -rs` passed 202 tests. The optional S3 preflight test was skipped without a dedicated bucket.
- `npm.cmd --prefix apps/web run typecheck`, `npm.cmd --prefix apps/web test` and `npm.cmd --prefix apps/web run build` passed with 49 unit tests.
- `npm.cmd --prefix tests/e2e test -- --grep CP-` uses browser fixtures for warning display, alarm separation, replay links and unpredicted crossings.
- `.venv/Scripts/python.exe packages/api-client/generate.py --check` confirmed that the generated client matches the API. All five import boundaries passed.
