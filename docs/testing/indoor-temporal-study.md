# Indoor temporal forecast experiment · 18 December 2026

## Data and scope

Forschungszentrum Jülich, Pedestrian Dynamics Data Archive. Use the published
PeTrack trajectories associated with the video experiments. No raw archive
videos were run through CrowdGuard. Credit the original investigators when
reusing their research data.

* [Adrian, Boltes, Holl, Sieben and Seyfried, Wuppertal entrance](https://doi.org/10.34735/ped.2018.1).
  All 24 runs at 25 fps. Gate approach x in [-0.6, 0.6), y in [0, 1.5) metres.
* [BaSiGo Düsseldorf 90° crossing](https://doi.org/10.34735/ped.2013.4).
  Ten D and G runs at 16 fps with metre coordinates. Four adjacent 2 × 2 m
  squares covering [-2, 2) on each axis. Other protocols excluded.

These are study regions chosen for this experiment. Density is the frame-mean
number of recorded points inside a region divided by its area. Tracking error,
geometry and missing observations affect this estimate. We exclude incomplete
seconds and seconds with missing whole frames. A covered frame with no points
in a particular study region contributes zero. Local video evaluation requires
positive average counts, valid timing and quality, and no NO_DETECTIONS warning.

The target is the next second's mean density. The four categories come from
CrowdGuard experimental density policy 0.2.0. They are **not** independent
danger, injury or evacuation labels. There is no approval for live severity.

## Protocol

Three consecutive seconds of mean density, end-minus-mean density and changes
in the mean feed a 16-unit GRU predicting a residual from the last mean.
These features avoid mixing physical distances with camera-specific pixels.
1,025 parameters, AdamW, absolute error, seed 42. Selected epoch 32 of 40
by validation MAE. No training on the two user recordings.

Keep both trials per Wuppertal participant group together. Test on runs
030/040, 110/120 and 230/240. Validate on 070/080 and 150/160. Train on the
remaining runs and all ten crossing runs. All four density bands occur in
each split. The entrance groups share a venue. The test split was chosen
after inspecting recording ranges. Overlapping sequences are correlated.
This is an exploratory benchmark with six held-out trials, not an independent
venue validation.

| Split | Sequences | Low | Caution | High | Critical | MAE last → GRU (people/m²) | Correct tiers last → GRU |
|---|---:|---:|---:|---:|---:|---:|---:|
| Train | 6727 | 3627 | 1644 | 1244 | 212 | 0.228 → 0.188 | 6040 → 6141 |
| Validation | 135 | 24 | 23 | 52 | 36 | 0.419 → 0.305 | 115 → 121 |
| Test | 299 | 44 | 64 | 52 | 139 | 0.388 → 0.339 | 261 → 262 |
| Studio | 28 | 7 | 7 | 14 | 0 | 0.029 → 0.064 | 28 → 28 |
| Hall | 32 | 0 | 32 | 0 | 0 | 0.187 → 0.139 | 32 → 31 |

The GRU predicted 14 of 38 changed tiers correctly, but changed 13 stable
tiers incorrectly. Critical misses went from four to three and false Critical
windows from six to seven. These are windows, not distinct alarm events.
The model missed 16 of 44 Low windows, up from ten. Small net improvement
does not justify deployment. Next evaluate on separately collected, measured
venues with independently reviewed incidents and event-level alarm timing.

## Local replay and reproduction

The synchronized GPU rerun processed the full studio (240 frames, 22.96 s)
and hall (331 frames, 32.49 s) together. All 84 zone densities matched the
[prior benchmark](indoor-gpu-benchmark.md). Forecasting then ran offline
on eligible windows. Neither recording changed tiers within a zone. The
hall area is illustrative. No cloud transfer, rendering or browser alarms
were measured in this run.

Save [entrance TXT archive](https://ped.fz-juelich.de/experiments/2018.01.23_Wuppertal_Entrance/data/2018crowdqueue/trajectories_txt.zip)
as var/indoor-study/entrance.zip and [crossing TXT archive](https://ped.fz-juelich.de/experiments/2013.06.19_Duesseldorf_Messe_BaSiGo/data/2013crossing_90/2013crossing_90_trajectories_txt.zip)
as var/indoor-study/crossing.zip. The trainer verifies both SHA-256 hashes.
Run from the repository root with NumPy, PyTorch and PyYAML installed.

    .venv/Scripts/python.exe scripts/train_indoor_gru.py var/indoor-study
    .venv/Scripts/python.exe -m pytest tests/core/test_indoor_gru.py tests/core/test_density_forecast.py -q

Optionally append paths to individual worker or API results JSON files for
replay. Each invocation replaces experimental-gru.pt and study.json in the
specified directory. Confusion matrices use actual rows and predicted columns
in ascending band order. The original weights have SHA-256
2b2bb840659f8991d823c50fd506c0222118929807e1ed24597636dc289b57e2.
