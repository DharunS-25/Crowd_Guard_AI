# CG-01 · Capacity warning benchmark

The offline evaluator measures how often a stored `capacity.v1` warning preceded a crossing in the same zone. It reads complete local `results.json` artifacts. It never runs the detector, changes zone limits or contacts a service.

**Indoor baseline** · One of six simulated crossings had advance warning (16.7%). The warning arrived two video seconds before the crossing. Both original recordings lacked configured limits, so their coverage is undefined.

## Run it

Use PowerShell from the repository root with the project virtual environment. Supply one or more complete result artifacts from the dashboard download. The example paths refer to the earlier [two-video replay](capacity-outlook.md) in local ignored storage. Substitute your saved results if using a different workspace.

```powershell
$recorded = 'var/capacity-check/1797656778'
$simulation = 'var/capacity-check/SIMULATION-ONLY-1797656926'

.venv/Scripts/python.exe scripts/evaluate_capacity.py "$recorded/studio/results.json" "$recorded/hall/results.json"
.venv/Scripts/python.exe scripts/evaluate_capacity.py --simulation "$simulation/studio/results.json" "$simulation/hall/results.json"
```

The default output is JSON on standard output. To save a report, append `--output var/recorded-capacity.json` to the first command or `--output var/simulated-capacity.json` to the second. The parent directory must exist. The evaluator refuses to overwrite an existing file.

Use `--simulation` for all hypothetical inputs. This flag labels the report and never changes a limit. The evaluator recognizes `SIMULATION-ONLY` in run IDs and refuses to mix tagged and untagged recordings. For unmarked files, the caller must know the provenance and keep hypothetical runs separate.

## How to read the report

- **Scope.** Each result belongs to an analysis and run. Windows are sorted by index within each camera and zone. Repeated runs, duplicate window indices within a group, mismatched identities and pages with a continuation cursor are rejected. Use complete artifacts rather than individual API pages.
- **Usable observations.** Require a positive whole-person limit, a nonnegative whole-person count, a stored outlook, OK quality and complete frame coverage. Missing detections, dropped frames, fallback timing and unreliable outlooks interrupt scoring. Exclusion counters are mutually exclusive, with missing limits counted first and absent outlooks second.
- **Crossings.** Count a transition from below the limit to at or above it across consecutive usable windows with the same limit. Include warm-up observations when counting crossings. Separate first-window and restart readings already at the limit. A gap, limit change or exclusion ends the current sequence.
- **Warning matches.** Compare a stored `approaching` warning with the next crossing through the end of its horizon, inclusive. The first qualifying warning earns credit. Additional warnings for the same crossing are duplicates and cannot claim a later crossing. A warning that expires without a crossing is false only when contiguous observations reach its deadline. A gap, early video end or unsampled deadline leaves it incomplete if no earlier crossing was observed.
- **Timing.** All timestamps use seconds from video start. Lead time equals crossing time minus the credited warning's issue time. The stored ETA predicts the delay and is distinct from observed lead time. Times within one microsecond are treated as equal at boundaries.
- **Aggregation.** Each zone includes warning events and missed crossing timestamps. Run and combined totals count each crossing once. Coverage is covered crossings divided by total crossings. The median uses only credited lead times. Undefined values are JSON `null`. An absence of false warnings in a tiny sample cannot establish reliability.

## Results on the two indoor recordings

The local video SHA-256 checksums matched their earlier source records. Each of the four saved results matched its artifact manifest by digest and length. Original and simulated copies had identical zone IDs, window times and end counts within each video. These checks reused the saved worker outputs and did not rerun inference.

| Original recording | Frames | Zone windows | Missing limit | Coverage |
|---|---:|---:|---:|---|
| Studio | 240 | 40 | 40 | Undefined |
| Hall | 331 | 44 | 44 | Undefined |

**Simulation only.** The following limits were test inputs. Neither was approved for a venue.

| Recording | Limit per zone | Usable windows | Started at or above | Crossings | Covered | Missed | Coverage |
|---|---:|---:|---:|---:|---:|---:|---:|
| Studio | 20 | 40 | 0 | 2 | 0 | 2 | 0% |
| Hall | 60 | 44 | 2 | 4 | 1 | 3 | 25% |
| Combined | — | 84 | 2 | 6 | 1 | 5 | 16.7% |

There was one warning, zero duplicates, zero false warnings and zero incomplete warnings in the simulation. Hall `sample-2` issued the warning at 5.00 s with a 1.71 s ETA and a 3.00 s horizon. The count reached the limit at 7.00 s, for 2.00 s of observed lead time.

| Recording | Zone | Missed crossings in video seconds |
|---|---|---|
| Studio | `lower-right` | 5, 9 |
| Hall | `sample-1` | 4, 8 |
| Hall | `sample-4` | 3 |

The reference is the detector's own tracked count. Independent human labels and longer held-out recordings are required to assess real crowd accuracy. Wall-clock alert latency is outside this benchmark.

## Regression check

```powershell
.venv/Scripts/python.exe -m pytest tests/core/test_evaluate_capacity.py tests/core/test_capacity.py -q --tb=short -rs
```

Synthetic cases cover hits, false and missed warnings, duplicate matches, partial follow-up, gaps, bad measurements, missing limits, isolation, time units, pooled coverage, simulated input separation and output protection.
