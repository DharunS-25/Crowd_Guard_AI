# CG-03 · Short-history capacity forecast comparison

## Experiment design

Compare the following three methods on the same contiguous, usable observations.
Use the [CG-01 benchmark](capacity-benchmark.md) rules for missing measurements,
window gaps, changes in limit, duplicate warnings and unfinished forecasts.
Keep each analysis, run, camera and zone separate. Do not change the stored
predictions, dashboard or risk policy.

| Method | Prediction at the end of a valid window |
|---|---|
| `capacity.v1` | Replay the stored projection exactly as issued. |
| `short_history.v1` | Estimate the latest rate of increase from two consecutive end counts and their elapsed video time. If the window also supplies signed accumulation in people per second, use the smaller of the two rates. |
| `unchanged` | Assume the current count will stay constant. This yields no advance warnings from below the limit. |

For the candidate, a positive rate implies a projected time to the limit
equal to the remaining places divided by that rate. Warn only from below the
limit and only within three current window durations. Start again after a
gap. A flat, falling or already-at-limit count generates no advance warning.
Do not treat cumulative line crossings, image motion or density as signed
inflow. Signed accumulation can describe the same change as the end counts.
It is not independent evidence.

The three-window horizon follows the normal cadence of the existing
[capacity outlook](../architecture/risk-assessment.md#experimental-capacity-outlook-v1).
The rule is fixed for this experiment. These two recordings were already
examined in CG-01 and CG-02. No training, parameter search or model selection
uses them.

## Findings on the two indoor recordings

**Keep the candidate offline.** It warned before two of six simulated crossings,
one more than the existing estimator. It also raised four false warnings.
On the same 44 decisions, it answered two more positive cases correctly and
four more negative cases incorrectly. Accuracy fell by 4.55 percentage points.

The original Studio recording had 240 frames and 40 zone windows. Hall had
331 frames and 44 zone windows. Local source checksums matched both earlier
records. The four saved results matched their manifest hashes and sizes.
Original and simulated files had the same zone counts and timestamps.
This comparison replays the recorded measurements without re-running detection.

Neither original recording had a configured limit. All 84 original windows
were excluded and the three methods returned null coverage and accuracy.
All scores below use the **separate simulation** with hypothetical limits of
20 people for each Studio zone and 60 people for each Hall zone. No real
venue limit was inferred. Later tracked counts provide the comparison labels.

### Crossing coverage and false warnings

| Method | Covered / observed | Missed | Warnings | False | Duplicate | Incomplete | False per zone-hour |
|---|---:|---:|---:|---:|---:|---:|---:|
| CG-01 stored estimator | 1/6 (16.7%) | 5 | 1 | 0 | 0 | 0 | 0 |
| Short history | 2/6 (33.3%) | 4 | 9 | 4 | 1 | 2 | 171.43 |
| Unchanged count | 0/6 (0%) | 6 | 0 | 0 | 0 | 0 | 0 |

A crossing starts below the limit and ends at or above it in consecutive
usable readings. Two Hall zones started at or above the limit and were
excluded from the crossing count until they returned below it. The first
valid warning gets credit for the next crossing inside its horizon. Additional
warnings for that crossing are duplicates. Warnings without an observed
deadline or a confirmed crossing are incomplete.

Exposure is the sum of all usable zone-window durations, including warm-up
and time at or above the limit. The simulation covers 40 + 44 = 84 zone-seconds.
Four false warnings divided by 84/3600 zone-hours gives 171.43. This rate
extrapolates from a very short recording. It cannot predict the hourly alarm
burden at a real venue. All four false warnings came from Hall.

| Method | Credited crossings | Minimum lead | Median lead | Maximum lead |
|---|---:|---:|---:|---:|
| CG-01 stored estimator | 1 | 2 s | 2 s | 2 s |
| Short history | 2 | 1 s | 2 s | 3 s |
| Unchanged count | 0 | — | — | — |

Lead time is the observed crossing time minus the issue time of the credited
warning, in video seconds. Processing and message delivery delays are excluded.

### Decision accuracy

For a below-limit count, ask whether the count will reach the limit within
the next three equal-length windows. Count a warning as yes and silence as
no, including during warm-up. Use only positions with three complete future
windows in the same segment. If a stored warning specifies a different
horizon, exclude that position for all three methods. In this replay each
window lasted one second. These overlapping decisions can refer to the same
crossing. They are not independent events.

| Method | True positives | True negatives | False positives | False negatives | Correct / decisions |
|---|---:|---:|---:|---:|---:|
| CG-01 stored estimator | 1 | 32 | 0 | 11 | 33/44 (75.0%) |
| Short history | 3 | 28 | 4 | 9 | 31/44 (70.5%) |
| Unchanged count | 0 | 32 | 0 | 12 | 32/44 (72.7%) |

The unchanged baseline answered 32 of 44 decisions correctly while missing
every crossing. Report both metrics together. The two candidate warnings
before the same Hall crossing count as separate correct decisions but earn
one crossing credit.

| Recording | CG-01 accuracy | Short-history accuracy | Unchanged accuracy | Crossing coverage in the same order |
|---|---:|---:|---:|---|
| Studio | 22/27 (81.5%) | 22/27 (81.5%) | 22/27 (81.5%) | 0/2, 0/2, 0/2 |
| Hall | 11/17 (64.7%) | 9/17 (52.9%) | 10/17 (58.8%) | 1/4, 2/4, 0/4 |

### Where the forecasts differed

- **Hall, sample-4.** The rise from 52 to 57 triggered a candidate warning at
  second 2 before the count reached 60 at second 3. The stored estimator was
  warming up. Rebounds at seconds 5, 6 and 8 generated false warnings.
- **Hall, sample-2.** The candidate warned at second 4, one second earlier
  than the stored warning. Both covered the crossing at second 7. The candidate
  warning at second 3 expired at second 6. Its warning at second 5 was a duplicate.
- **Hall, sample-1.** Counts fell before the crossings at seconds 4 and 8.
  Neither growth-based method predicted them.
- **Studio, lower-right.** Counts stayed at 19 before reaching 20 at seconds
  5 and 9. A projection that requires a positive recent rate cannot anticipate
  those jumps.

This small exploratory replay cannot establish generalization or count
accuracy. A longer, independently annotated evaluation must include sudden
jumps and reversals, stable periods near the limit, and detection dropouts.

## Reproduce the experiment

Run from the repository root in PowerShell. Use complete local results files.
The paths below point to the prior ignored replay outputs. Keep original and
simulation reports separate. The command prints JSON and supports
`--output` for a new file. It refuses to overwrite existing files.

```powershell
$recorded = 'var/capacity-check/1797656778'
$simulation = 'var/capacity-check/SIMULATION-ONLY-1797656926'
.venv/Scripts/python.exe scripts/compare_capacity_forecasts.py "$recorded/studio/results.json" "$recorded/hall/results.json"
.venv/Scripts/python.exe scripts/compare_capacity_forecasts.py --simulation "$simulation/studio/results.json" "$simulation/hall/results.json"
.venv/Scripts/python.exe -m pytest tests/core/test_compare_capacity_forecasts.py tests/core/test_evaluate_capacity.py tests/core/test_capacity.py -q --tb=short -rs
```

The JSON includes counts and lead-time summaries for each run and the
pooled sample. Each method's event list records zone, camera, warning and
crossing times where applicable. No eligible observations means undefined
rates. A direct recount of the saved trajectories reproduced all three
decision matrices and crossing totals.
